
import sys, os
import torch
import torch.nn as nn
import numpy as np
import pdb
from ultralytics import YOLO

from detectron2.config import get_cfg
from detectron2.engine import DefaultPredictor

sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'Detic/third_party/CenterNet2'))

from centernet.config import add_centernet_config
from detic.config import add_detic_config
from detic.modeling.utils import reset_cls_test
from detic.predictor import get_clip_embeddings

import clip
from PIL import Image

class Clip(nn.Module):
  def __init__(self, download_root = None):
    super().__init__()
    self.model, self.transform = clip.load("ViT-B/16", jit=False, download_root=download_root)
    self._device = nn.Parameter(torch.empty(0))
    self.model.eval()

  @torch.no_grad()    
  def forward(self, x):
    features = self.model.encode_image(x)

    return features.cpu().detach().squeeze().numpy()

  def prepare_window(self, window):
    new_window = torch.from_numpy(np.array([ self.transform(Image.fromarray(frame)) for frame in window  ]))
  
    return new_window.to(self._device.device)

def yolo_eval(a = None):
  return None  

class ObjDetector(nn.Module):
  def __init__(self, path):
    super().__init__()

    self._device = nn.Parameter(torch.empty(0))
    self.yolo = YOLO(path)
    self.yolo.eval = yolo_eval #to work with: torch.multiprocessing.set_start_method('spawn')

  @torch.no_grad()
  def forward(self, x):
    boxes = self.yolo(x, verbose=False)
    classes = boxes[0].names
    boxes = boxes[0].boxes    

    return boxes.conf.cpu().numpy(), boxes.xyxyn.cpu().numpy(), [ classes[ int(box[-1]) ] for box in boxes.data.cpu().numpy().astype(int) ]

  def prepare_window(self, window):  
    return window
  
  @property
  def vocabulary(self):
    pass

  @vocabulary.setter  
  def vocabulary(self, value):
    pass

class ObjDetector_zeroshot(nn.Module):
  def __init__(self):
    super().__init__()

    self._device = nn.Parameter(torch.empty(0))
    self.__vocab = None

    #general detectron config
    cfg = get_cfg()
    
    #detic needed config
    add_centernet_config(cfg)
    add_detic_config(cfg)

    cfg.merge_from_file(os.path.join(os.path.dirname(__file__), "Detic/configs/Detic_LCOCOI21k_CLIP_SwinB_896b32_4x_ft4x_max-size.yaml"))

    cfg.MODEL.WEIGHTS = 'https://dl.fbaipublicfiles.com/detic/Detic_LCOCOI21k_CLIP_SwinB_896b32_4x_ft4x_max-size.pth'
    cfg.MODEL.ROI_HEADS.SCORE_THRESH_TEST = 0.5  # set threshold for this model
    cfg.MODEL.ROI_BOX_HEAD.ZEROSHOT_WEIGHT_PATH = 'rand'
    cfg.MODEL.ROI_HEADS.ONE_CLASS_PER_PROPOSAL = True
    cfg.MODEL.ROI_BOX_HEAD.CAT_FREQ_PATH = os.path.join(os.path.dirname(__file__), "Detic", cfg.MODEL.ROI_BOX_HEAD.CAT_FREQ_PATH)

    self.predictor = DefaultPredictor(cfg)

  @property
  def vocabulary(self):
    return self.__vocab
  
  @vocabulary.setter
  def vocabulary(self, value):
    if self.__vocab is None or sorted(self.__vocab) != sorted(value):
      self.__vocab = value
      reset_cls_test(self.predictor.model, get_clip_embeddings(self.__vocab), len(self.__vocab))

  @torch.no_grad()
  def forward(self, x):
    output = self.predictor(x)["instances"].to("cpu")
    height, width, _ = x.shape
    boxes = output.pred_boxes.tensor.numpy()

    return output.scores.numpy(), np.array([ bbox / (width, height, width, height) for bbox in boxes ]), [ self.__vocab[ pred ] for pred in output.pred_classes.numpy() ]
  
  def prepare_window(self, window):  
    return window