
import os
import torch
import sys
import numba
import pandas as pd
import pdb

##https://stackoverflow.com/questions/44131691/how-to-clear-cache-or-force-recompilation-in-numba  
##https://numba.pydata.org/numba-doc/0.48.0/developer/caching.html#cache-clearing
##https://numba.pydata.org/numba-doc/0.48.0/reference/envvars.html#envvar-NUMBA_CACHE_DIR
#to save numba cache out the /home folder
main_cache_path = os.path.join("/vast", os.path.basename(os.path.expanduser("~")))
clip_download_root = None
omni_path = os.path.join(os.path.expanduser("~"), ".cache/torch/hub/facebookresearch_omnivore_main")

if os.path.isdir(main_cache_path):
  cache_path = os.path.join(main_cache_path, "cache")

  if not os.path.isdir(cache_path):
    os.mkdir(cache_path)

  numba.config.CACHE_DIR = cache_path   #default: ~/.cache
  clip_download_root = os.path.join(cache_path, "clip") #default: ~/.cache/clip
  os.environ["CLIP_CACHE_DIR"] = clip_download_root
  
  cache_path = os.path.join(cache_path, "torch", "hub")

  if not os.path.isdir(cache_path):
    os.makedirs(cache_path)

  torch.hub.set_dir(cache_path) #default: ~/.cache/torch/hub  
  omni_path = os.path.join(cache_path, "facebookresearch_omnivore_main")

  #default: ~/
  os.environ["FVCORE_CACHE"] = os.path.join(main_cache_path, "cache")

#to work with: torch.multiprocessing.set_start_method('spawn')
sys.path.append(omni_path)


##From: https://github.com/VIDA-NYU/Perception-training
##step_recog/datasets/milly/Milly_multifeature_v4
def remove_overlap(vid_ann):
  # pdb.set_trace()
  aux_list = []
  vid_ann["split"] = vid_ann["verb_class"]
  
  for _, step_ann in vid_ann.iterrows():
    if len(aux_list) == 0:
      aux_list.append(step_ann)
    else:
      processed = False

      for i, prev in enumerate(aux_list.copy()):
        ## prev                  |----------------------|  =>             |----------------------|
        ## step_ann  |----------------------|              => |----------|            
        if step_ann.start_frame < prev.start_frame and prev.start_frame <= step_ann.stop_frame and step_ann.stop_frame <= prev.stop_frame:
          # if prev.start_frame == 1498 and prev.stop_frame == 1572:
          #   pdb.set_trace()
          processed = True

          step_ann.stop_frame = prev.start_frame - 1
          step_ann.split = str(step_ann) + "_p1"

          if step_ann.start_frame <= step_ann.stop_frame:
            aux_list.append(step_ann)
        ## prev      |----------------------|              => |----------|
        ## step_ann              |----------------------|  =>             |----------------------|
        elif prev.start_frame < step_ann.start_frame and step_ann.start_frame <= prev.stop_frame and prev.stop_frame <= step_ann.stop_frame:
          # if prev.start_frame == 1498 and prev.stop_frame == 1572:
          #   pdb.set_trace()
          processed = True
          p1 = prev.copy()

          del aux_list[i]

          p1.stop_frame  = step_ann.start_frame - 1
          p1.split = str(p1.split) + "_p1"    

          if p1.start_frame <= p1.stop_frame:
            aux_list.append(p1)

          aux_list.append(step_ann)
        ## prev      |--------------------------|  => |---|               |------|
        ## step_ann       |-------------|          =>      |-------------|            
        elif prev.start_frame <= step_ann.start_frame and step_ann.stop_frame <= prev.stop_frame:
          # if prev.start_frame == 1498 and prev.stop_frame == 1572:
          #   pdb.set_trace()
          processed = True
          p1 = prev.copy()
          p2 = prev.copy()

          del aux_list[i]

          p1.stop_frame  = step_ann.start_frame - 1
          p1.split = str(p1.split) + "_p1"

          p2.start_frame = step_ann.stop_frame + 1
          p2.split = str(p2.split) + "_p2"

          if p1.start_frame <= p1.stop_frame:
            aux_list.append(p1)

          aux_list.append(step_ann)

          if p2.start_frame <= p2.stop_frame:
            aux_list.append(p2)
        ## prev           |-------------|          =>      |-------------|                      
        ## step_ann  |--------------------------|  => |---|               |------|
        elif step_ann.start_frame <= prev.start_frame and prev.stop_frame <= step_ann.stop_frame:
          # if prev.start_frame == 1498 and prev.stop_frame == 1572:
          #   pdb.set_trace()
          processed = True
          prev_aux = prev.copy()

          del aux_list[i]

          p1 = step_ann.copy()
          p2 = step_ann.copy()            

          p1.stop_frame  = prev_aux.start_frame - 1
          p1.split = str(p1.split) + "_p1"

          p2.start_frame = prev_aux.stop_frame + 1
          p2.split = str(p2.split) + "_p2"

          if p1.start_frame <= p1.stop_frame:
            aux_list.append(p1)

          aux_list.append(prev_aux)

          if p2.start_frame <= p2.stop_frame:
            aux_list.append(p2)                 

      if not processed:
        aux_list.append(step_ann) 
  
  # pdb.set_trace()  
  aux_list = pd.DataFrame(aux_list)
  aux_list.reset_index(drop=True, inplace=True)

  return aux_list

##From: https://github.com/VIDA-NYU/Perception-training
##step_recog/datasets/milly/Milly_multifeature_v4
def fill_gap(vid_ann, nframes, nsteps):
  aux_list = []
  prev = None

  for idx, step_ann in vid_ann.iterrows():
    p1 = step_ann.copy()
    p1.narration = "No step"
    p1.verb_class = nsteps
    p1.split = p1.verb_class
    p1.all_nouns = "[]"

    if (idx == 0 and step_ann.start_frame > 1) or (prev is not None and step_ann.start_frame - prev.stop_frame > 1):
      p1.start_frame =  1 if idx == 0 else prev.stop_frame + 1
      p1.stop_frame = step_ann.start_frame - 1

      aux_list.append(p1)

    aux_list.append(step_ann)
    prev = step_ann      
    
    if idx == vid_ann.shape[0] - 1 and step_ann.stop_frame < nframes:
      p1 = p1.copy()
      p1.start_frame = step_ann.stop_frame + 1
      p1.stop_frame = nframes

      aux_list.append(p1)

  aux_list = pd.DataFrame(aux_list)
  aux_list.reset_index(drop=True, inplace=True)

  return aux_list
