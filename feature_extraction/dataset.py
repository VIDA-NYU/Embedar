
import os
import glob
import pdb
import math
import ast
import numpy as np
import moviepy as mpy
import pandas as pd
from enum import IntEnum

from utils import remove_overlap, fill_gap

class WINDOW_INIT_TYPE(IntEnum): 
  ### video  |-----------------------------------------------------|
  ### window |-------------|
  HEAD  = 0       
  ### video         |-----------------------------------------------------|
  ### window |-------------|  
  CENTER = 1
  ### video                |-----------------------------------------------------|
  ### window |-------------|    
  TAIL   = 2

class VideoFileClip_Adapter():
  def __init__(self, path):
    self.__video = mpy.VideoFileClip(path)

  def release(self):
    pass

  @property
  def n_frame(self):
    return math.ceil(self.__video.duration * self.__video.fps)

  @property
  def fps(self):
    return self.__video.fps

  def __getitem__(self, index):
    if isinstance(index, slice):
      start = 0 if index.start is None else index.start
      stop  = self.n_frame if index.stop is None else index.stop
      step  = 1 if index.step is None else index.step

      return [ self.__video.get_frame(idx / self.__video.fps) for idx in range(start, stop, step) ]
    elif isinstance(index, int):
      if 0 <= index < self.n_frame:
        return self.__video.get_frame(index / self.__video.fps)
      
      raise IndexError("Frame index out of range")
    
    raise TypeError("Invalid argument type")

class LoadVideoFrames():
  def __init__(self, path, window_size = 2, hop_size = 0.5, w_type = WINDOW_INIT_TYPE.TAIL, label_path = None, count_label = 0, n_batch = None, batch_index = None):
    self.window_size = window_size   #seconds
    self.hop_size = hop_size         #percentage of seconds
    self.window_init_type = w_type

    self.__video_path = [ vd for vd in glob.glob(os.path.join(path, "*")) ]

    if n_batch is not None and batch_index is not None:
      batch = np.array_split(self.__video_path, n_batch)
      self.__video_path = batch[batch_index]

    self.__video_path = sorted(self.__video_path, key=os.path.getsize)

    self.annotations = None if label_path is None else pd.read_csv(label_path, usecols=['video_id','start_frame','stop_frame','narration','verb_class', 'all_nouns', 'video_fps'])
    self.count_label = count_label

    self.__window_limit = []

  def __len__(self):
    return len(self.__video_path)
  
  def __get_window_label(self, vid_ann, stop_frame):
    if vid_ann is not None:
      for _, step_ann in vid_ann.iterrows():
        if step_ann.start_frame <= stop_frame and stop_frame <= step_ann.stop_frame:
          return int(step_ann.verb_class), step_ann.narration, ast.literal_eval(step_ann.all_nouns)

    return None, None, None 

  def __get_windows__(self, video, video_id):
    stop_frame  = 1
    start_frame = int(stop_frame - video.fps * self.window_size + 1)

    if self.window_init_type == WINDOW_INIT_TYPE.HEAD:
      start_frame = 1 
      stop_frame  = int(start_frame + video.fps * self.window_size - 1)
    elif self.window_init_type == WINDOW_INIT_TYPE.CENTER:  
      stop_frame  = 1 + int(video.fps * self.window_size / 2) 
      start_frame = int(stop_frame - video.fps * self.window_size + 1)

    last_window = False
    video_windows = []
    count_limit_out = 0    
    vid_ann = None

    if self.annotations is not None:
      vid_ann = self.annotations[self.annotations.video_id==video_id]
      vid_ann = vid_ann.sort_values(by="start_frame")
      vid_ann = remove_overlap(vid_ann.copy())
      vid_ann = fill_gap(vid_ann.copy(), video.n_frame, self.count_label)

    while count_limit_out < 2:
      label, label_desc, all_nouns = self.__get_window_label(vid_ann, stop_frame)

      video_windows.append({
        ##always starts with 1
        "start_frame": max(start_frame, 1), 
        "stop_frame": stop_frame,
        "window_frame_size": int(video.fps * self.window_size),
        "last_window": last_window,
        "label": label,
        "label_desc": label_desc,
        "nouns": all_nouns
      })

      start_frame += int(video.fps * self.window_size * self.hop_size)
      stop_frame   = min(int(start_frame - 1 + video.fps * self.window_size), video.n_frame)

      if stop_frame == video.n_frame:
        last_window = True
        count_limit_out += 1

    return video_windows

  @property
  def n_window(self):
    return len(self.__window_limit)

  def video_id(self, index):
    video_id = os.path.basename(self.__video_path[index])

    return video_id.split(".")[0]

  def __getitem__(self, index):
    video_adapt = VideoFileClip_Adapter(self.__video_path[index])
    self.__window_limit = self.__get_windows__(video_adapt, self.video_id(index))

    try:
      for window in self.__window_limit:
        window_frames = video_adapt[ window["start_frame"] - 1 : window["stop_frame"] ]

        #Applies last-frame padding AFTER the window
        if window["last_window"]:
          pad_frame     = window_frames[-1]
          window_frames = window_frames + [pad_frame] * (window["window_frame_size"] - len(window_frames))
        #Applies first-frame padding BEFORE the window  
        else:  
          pad_frame     = window_frames[0]
          window_frames = [pad_frame] * (window["window_frame_size"] - len(window_frames)) + window_frames

        yield ( video_adapt.fps, [window["start_frame"], window["stop_frame"]], window_frames, window["label"], window["label_desc"], window["nouns"] )
    finally:        
      self.__window_limit = []
