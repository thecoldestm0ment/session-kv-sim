"""Local-only scheduler overlay. No original source edited."""
import os,sys,importlib.abc,importlib.machinery
if os.environ.get('P3_CONTROL_DIR'):
 TARGET='sglang.srt.managers.scheduler'
 class Loader(importlib.abc.Loader):
  def __init__(self,base):self.base=base
  def create_module(self,spec):return self.base.create_module(spec)
  def exec_module(self,mod):
   self.base.exec_module(mod)
   from p3_control import install
   install(mod.Scheduler)
 class Finder(importlib.abc.MetaPathFinder):
  def find_spec(self,fullname,path=None,target=None):
   if fullname!=TARGET:return None
   spec=importlib.machinery.PathFinder.find_spec(fullname,path,target)
   if spec is not None:spec.loader=Loader(spec.loader)
   return spec
 sys.meta_path.insert(0,Finder())
