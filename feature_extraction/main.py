import argparse
import sys
import torch
import tqdm
import numpy as np
import os
import random
import cv2
from sklearn.metrics import pairwise_distances

import dataset
import utils
from basic_models import Clip, ObjDetector, ObjDetector_zeroshot
from models import Omnivore, SlowFast, Avion

SEED_VALUE = 1109

def extract_metrics(window, metrics, index):
  frame = cv2.cvtColor(window[index], cv2.COLOR_RGB2HLS)
  metrics.setdefault("hls_l_avg", []).append(np.mean(frame[:, :, 1]))

def extract_features(args, replace = False, use_medoid = True):
  random.seed(SEED_VALUE)
  np.random.seed(SEED_VALUE)
  torch.manual_seed(SEED_VALUE)  

  data = dataset.LoadVideoFrames(args.source_path, window_size = args.winow_size, hop_size = args.hop_size, label_path = args.step_label, count_label = args.count_label, n_batch = args.n_batch, batch_index = args.batch_index)

  omni = Omnivore().to("cuda")
  slowfast = SlowFast().to("cuda")
  avion = Avion().to("cuda")
  clip = Clip(utils.clip_download_root).to("cuda")  
  obj_detector = ObjDetector_zeroshot().to("cuda") if args.obj_detect is None else ObjDetector(args.obj_detect).to("cuda")

  for idx in range(len(data)):
    progress = tqdm.tqdm(desc="Video {}/{} ".format(idx + 1, len(data)), bar_format='{desc}{percentage:3.0f}%|{bar:50}{r_bar}')
    progress.set_postfix({"doing":["loading"], "done": []})


    omni_features = []
    slowfast_features = []
    avion_features = []
    obj_detected_bbox = []
    obj_detected_conf = []
    obj_detected_class = []
    window_medoid = []
    limits = []
    label = [] 
    label_desc = []
    metrics = {}

    feature_path = os.path.join(args.output_path, "{}-features.npz".format(data.video_id(idx)))

    if not os.path.isfile(feature_path) or replace:
      reset_progress = True
      cache_path = os.path.join(args.output_path, "tmp_{}-batch_{}-idx.npz".format(args.n_batch, args.batch_index) if args.n_batch else "tmp.npz")
      second_path = os.path.join(args.output_path, "old", "tmp_{}-batch_{}-idx.npz".format(args.n_batch, args.batch_index) if args.n_batch else "tmp.npz")
      cache = {"video_id": data.video_id(idx), "window_medoid": [], "omnivore": [], "slowfast": [], "avion": [], "objects_conf": [], "objects_bbox": [], "objects_class": []}

      if os.path.isfile(cache_path):
        try:
          cache = np.load(cache_path, allow_pickle=True)
          cache = dict(cache)
        except Exception as e:
          try:
            print("ERROR cache 1:", e)  

            if os.path.isfile(second_path):
              cache = np.load(second_path, allow_pickle=True)
              cache = dict(cache)
          except Exception as e:
            print("ERROR cache 2:", e)  
        finally:
          if cache["video_id"] != data.video_id(idx):
            cache = {"video_id": data.video_id(idx), "window_medoid": [], "omnivore": [], "slowfast": [], "avion": [], "objects_conf": [], "objects_bbox": [], "objects_class": []}

      for jdx, (fps, limit, window, lb, lb_desc, vocab) in enumerate(data[idx]):
        if reset_progress:
          progress.reset(total = data.n_window)
          reset_progress = False

        limits.append(limit)
        label.append(lb)
        label_desc.append(lb_desc)

        progress.update(1)
        save_cache = True

        #============================ OMNIVORE ============================#
        progress.set_postfix({"doing":["omnivore"], "done": ["loading"]})
        
        if jdx < len(cache["omnivore"]):
          save_cache = False
          omni_features.append(cache["omnivore"][jdx])
        else:
          omni_window = omni.prepare_window(window)
          omni_features.append(omni(omni_window))  #shape = 1024
          torch.cuda.empty_cache()

          cache["omnivore"] = omni_features

        #============================ SLOWFAST ============================#
        progress.set_postfix({"doing":["slowfast"], "done": ["loading", "omnivore"]})
        
        if jdx < len(cache["slowfast"]):
          save_cache = False
          slowfast_features.append(cache["slowfast"][jdx])
        else:          
          slowfast_window = slowfast.prepare_window(window)
          slowfast_features.append(slowfast(slowfast_window)) #shape = 2304
          torch.cuda.empty_cache()   

          cache["slowfast"] = slowfast_features

        #============================ AVION ============================#
        progress.set_postfix({"doing":["avion"], "done": ["loading", "omnivore", "slowfast"]})
        
        if jdx < len(cache["avion"]):
          save_cache = False
          avion_features.append(cache["avion"][jdx])
        else:                  
          avion_window = avion.prepare_window(window)

          ## https://github.com/TimDettmers/bitsandbytes/issues/240#issuecomment-1621684878
          with torch.autocast("cuda"):
            avion_features.append(avion(avion_window)) #shape = 1024
          
          torch.cuda.empty_cache()

          cache["avion"] = avion_features

        #============================ FRAME TO REPRESENT THE WINDOW ============================#        
        progress.set_postfix({"doing":["clip"], "done": ["loading", "omnivore", "slowfast", "avion"]})
        
        if jdx < len(cache["window_medoid"]):
          save_cache = False
          window_medoid.append(cache["window_medoid"][jdx])
        else:
          ##frame_indices values start with 1 
          frame_indices = [i for i in range(limit[0], limit[1] + 1)]
          clip_medoid = 0

          if len(frame_indices) > 1:
            if limit[0] == 1:
              clip_window = clip.prepare_window(window[-len(frame_indices):])
            else:
              clip_window = clip.prepare_window(window[:len(frame_indices)])

            clip_features = clip(clip_window) #shape = 512
            clip_centroid = clip_features.mean(axis = 0)
            clip_features = np.append(clip_centroid[None], clip_features, axis = 0)
            #distances from the average centroid
            dist_clip     = pairwise_distances(clip_features, metric = "cosine")
            clip_medoid   = dist_clip[0].argsort()[1] - 1

          window_medoid.append(frame_indices[clip_medoid])
          torch.cuda.empty_cache()

          cache["window_medoid"] = window_medoid

        #============================ Object detection with YOLO or Detic ============================#
        ## frame_index = update["window_medoid"][jdx] - limit[0] if use_medoid else -1
        progress.set_postfix({"doing":["object"], "done": ["loading", "omnivore", "slowfast", "avion", "clip"]})
        
        if jdx < len(cache["objects_conf"]):
          save_cache = False
          frame_index = cache["window_medoid"][jdx] - limit[0]

          obj_detected_conf.append(cache["objects_conf"][jdx])
          obj_detected_bbox.append(cache["objects_bbox"][jdx])
          obj_detected_class.append(cache["objects_class"][jdx])           
        else:
          ##`frame_indices` has values that starts with 1 but to access `window` real it should be adjusted by `limit[0]`
          ## if use_medoid is False, it always takes the last image in `window`
          frame_index = frame_indices[clip_medoid] - limit[0] if use_medoid else -1

          conf, bbox, classes = [], [], []

          if len(vocab) > 0:
            obj_detector.vocabulary = vocab
            obj_window = obj_detector.prepare_window(window[frame_index])
            conf, bbox, classes = obj_detector(obj_window)

          obj_detected_conf.append(conf)
          obj_detected_bbox.append(bbox)
          obj_detected_class.append(classes)

          torch.cuda.empty_cache()

          cache["objects_conf"] = obj_detected_conf
          cache["objects_bbox"] = obj_detected_bbox
          cache["objects_class"] = obj_detected_class

        #============================ METRICS ============================#        
        progress.set_postfix({"doing":["metrics"], "done": ["loading", "omnivore", "slowfast", "avion", "clip", "object"]})
        
        extract_metrics(window, metrics, frame_index)

        #============================ FRAME ============================#
        progress.set_postfix({"doing":["frame"], "done": ["loading", "omnivore", "slowfast", "avion", "clip", "object", "metrics"]})
        parent_path = os.path.dirname(args.output_path).replace("scratch", "vast")
        base_path =  "medoid_frame_" + os.path.basename(args.output_path)
        frame_path = os.path.join(parent_path, "window_frames", base_path)

        if not os.path.isdir(frame_path):
          os.makedirs(frame_path)

        name_pattern = "{}_w{}_f{}.jpg"
        frame_name = os.path.join(name_pattern.format(data.video_id(idx), jdx + 1, window_medoid[jdx]))
        frame = cv2.cvtColor(window[frame_index], cv2.COLOR_RGB2BGR)
        cv2.imwrite(os.path.join(frame_path, frame_name), frame)

        #============================ CACHE ============================#
        if save_cache:
          cache["window_medoid"] = np.array(window_medoid)
          cache["omnivore"] = np.array(omni_features)
          cache["slowfast"] = np.array(slowfast_features)
          cache["avion"] = np.array(avion_features)
          cache["objects_conf"] = np.array(obj_detected_conf, dtype=object)
          cache["objects_bbox"] = np.array(obj_detected_bbox, dtype=object)
          cache["objects_class"] = np.array(obj_detected_class, dtype=object)

          try:
            if os.path.isfile(cache_path):
              if not os.path.isdir(os.path.dirname(second_path)):
                os.makedirs(os.path.dirname(second_path))  
              os.rename(cache_path, second_path)
          finally:
            np.savez(cache_path, **cache)

      progress.close()

      ##load with allow_pickle=True because of dtype=object
      np.savez(feature_path,
                fps=fps,
                window_limit=limits,
                window_medoid=np.array(window_medoid),
                omnivore=np.array(omni_features), 
                slowfast=np.array(slowfast_features), 
                avion=np.array(avion_features),
                objects_conf=np.array(obj_detected_conf, dtype=object),
                objects_bbox=np.array(obj_detected_bbox, dtype=object),
                objects_class=np.array(obj_detected_class, dtype=object),
                label=np.array(label),
                label_desc=np.array(label_desc),
                **metrics
                )

      if os.path.isfile(cache_path):
        os.remove(cache_path)
      if os.path.isfile(second_path):
        os.remove(second_path)

  progress.close()  

def parse_action(args, parser):
  param = ""

  if args.step_label is not None and args.count_label is None:
      param = "-c/--count"   
  if args.n_batch is not None and args.batch_index is None:
      param = "-bi/--batch_index"   


  if param != "": 
    parser.error('the following arguments are required when --label is defined: {}'.format(param))

  extract_features(args)


def main(*args):
  parser = argparse.ArgumentParser(description="Conversion of dataset structure")
  parser.add_argument("-s", "--source", help = "Videos folder", dest = "source_path", required = True)
  parser.add_argument("-o", "--output", help = "Output feature path", dest = "output_path", required = True)
  parser.add_argument("-d", "--detector", help = "Object detector", dest = "obj_detect", required = False, default = None)
  parser.add_argument("-ws", "--window-size", help = "Window size in seconds (default 2)", dest = "winow_size", required = False, default = 2, type = int)  
  parser.add_argument("-hs", "--hop-size", help = "Hop size in % (default 0.5)", dest = "hop_size", required = False, default = 0.5, type = float)    
  parser.add_argument("-l", "--label", help = "Step labels", dest = "step_label", required = False, default = None)
  parser.add_argument("-c", "--count", help = "Total number of labels", dest = "count_label", required = False, default = None)
  
  parser.add_argument("-b", "--batch", help = "Total number of video batches", dest = "n_batch", required = False, default = None, type = int)
  parser.add_argument("-bi", "--batch_index", help = "Specific batch index", dest = "batch_index", required = False, default = None, type = int)

  parser.set_defaults(func = parse_action)
  
  args = parser.parse_args()
  args.func(args, parser)    

if __name__ == "__main__":
  main(*sys.argv[1:])
