"""Shape/precision smoke measurement, no training data or quality claims."""
import time,torch
print(torch.__version__,torch.cuda.get_device_name(0))
torch.manual_seed(271)
for device in ('cpu','cuda'):
 torch.set_num_threads(6)
 if device=='cuda': torch.cuda.reset_peak_memory_stats()
 x=torch.rand(192,16,device=device,dtype=torch.float64)
 y=torch.randn(36,1,device=device,dtype=torch.float64)
 s=torch.tensor(0.,device=device,dtype=torch.float64,requires_grad=True)
 def run():
  k=torch.exp(-torch.cdist(x,x).square()*s.exp())
  l=torch.linalg.cholesky(k[:36,:36]+.03*torch.eye(36,device=device))
  a=torch.cholesky_solve(y,l)
  loss=(y.T@a)*.5+l.diag().log().sum()
  loss.backward()
  s.grad=None
  with torch.no_grad():
   post=k-k[:,:36]@torch.cholesky_solve(k[:36],l)
   samples=torch.linalg.cholesky(post+torch.eye(192,device=device)*1e-6)@torch.randn(192,256,device=device,dtype=x.dtype)
   # candidate x fantasy x alternative x regime, chunked over candidate
   best=[]
   for m in post.reshape(64,3,192).split(16):
    util=(samples[:,:64].T[None]+m.mean(1)[:,None]).reshape(-1,64,64,3).amin(-1)
    best.append(util.amax(-1).mean(-1))
   return torch.cat(best).argmax().item()
 for i in range(4):run()
 t=time.perf_counter()
 for i in range(30):run()
 print(device,round((time.perf_counter()-t)*1000/30,2),'ms/block',round(torch.cuda.max_memory_allocated()/2**20,1) if device=='cuda' else '-', 'MiB peak tensor allocation')
