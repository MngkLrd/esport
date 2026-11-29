"""Rebuild the V3 material atlas from original donor UVs and authored panel maps.
Usage: python materials_v4.py donor.package v3.package v4.package
Requires build.py, rebuild.py, preview.py, numpy, scipy, opencv, Pillow, numba.
"""
import sys,struct as S,zlib
from pathlib import Path
import numpy as np, cv2
from scipy.ndimage import distance_transform_edt
import build as b, rebuild as r, preview as pv
TILES={'jacket':(.014,.56,.515,.735),'pants':(.575,.755,.515,.635),'boots':(.775,.985,.515,.635),'gloveL':(.575,.77,.65,.735),'gloveR':(.79,.985,.65,.735), 'cape':(.014,.265,.75,.985),'panel':(.28,.455,.75,.985),'lining':(.47,.59,.75,.985),'sash':(.605,.735,.75,.985),'collar':(.75,.845,.75,.85),'waist':(.75,.845,.865,.985),'metal':(.86,.985,.75,.82),'gem':(.86,.985,.835,.90),'laces':(.86,.985,.915,.985)}
LABEL={3:'jacket',42:'pants',49:'boots',188:'boots',0:'gloveL',332:'gloveR'}

def coords(name,q):
 a,c,d,e=TILES[name]; pad=.006; return np.c_[a+pad+(c-a-2*pad)*q[:,0],d+pad+(e-d-2*pad)*q[:,1]]

def tile_name(name):
 if name=='standing collar':return 'collar'
 if name=='tailored waist bridge':return 'waist'
 if name=='crimson sash':return 'sash'
 if name=='black asymmetric front panel':return 'panel'
 if name=='red panel lining':return 'lining'
 if name in ('crimson shoulder cape','cape reverse'):return 'cape'
 if name=='boot laces':return 'laces'
 if 'ruby' in name:return 'gem'
 return 'metal'

def rewrite(donor,old,model,bounds):
 out=bytearray(old); p,u,f=b.geom(out); dp,du,df=b.geom(donor); nv=len(dp); assert len(p)==nv+sum(len(x[1]) for x in model.parts)
 labels=model.labels if nv==len(model.p) else model.labels[model.tree.query(np.c_[dp,du*.35])[1]]
 for i,name in LABEL.items():
  m=np.flatnonzero(labels==i); lo,hi=bounds[name]; u[m]=coords(name,np.clip((du[m]-lo)/(hi-lo),0,1))
 at=nv
 for name,points,n,t,uvs,ff in model.parts:
  old_zone=next(k for k,(a,c,d,e) in r.ZONES.items() if a<=uvs[0,0]<=c and d<=uvs[0,1]<=e); a,c,d,e=r.ZONES[old_zone]; q=(uvs-[a+.004,d+.004])/[c-a-.008,e-d-.008]; u[at:at+len(points)]=coords(tile_name(name),np.clip(q,0,1)); at+=len(points)
 at=nv+len(model.parts[0][1]); count=len(model.parts[1][1]); ring=p[at:at+count].reshape(15,65,3); assert model.parts[1][0]=='tailored waist bridge'
 v=np.linspace(0,1,15)[:,None]; ring[:,:,1]-=.025*(1-v); ring[:,:,0]*=1-.035*np.sin(np.pi*v); ring[:,:,2]*=1-.025*np.sin(np.pi*v)
 return bytes(out)

def disable_old(raw):
 a=bytearray(raw); k,v,e,tail=r.layout(a); count=S.unpack_from('<I',a,e+5)[0]
 a[e+9:tail]=bytes(count*2)
 return bytes(a)

def tile_color(name,W,H,src,bounds):
 y,x=np.mgrid[0:H,0:W].astype(np.float32); U=x/max(W-1,1); V=y/max(H-1,1); rng=np.random.default_rng(591+sum(map(ord,name)))
 noise=rng.normal(0,1,(H,W)).astype(np.float32); weave=(np.sin(x*2.15)*np.sin(y*2.7))*.85+noise*.65
 if name in bounds:
  lo,hi=bounds[name]; xx=(lo[0]+U*(hi[0]-lo[0]))*src.shape[1]-.5; yy=(lo[1]+V*(hi[1]-lo[1]))*src.shape[0]-.5
  d=cv2.remap(src,xx.astype('f4'),yy.astype('f4'),cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE); lum=d[:,:,:3]@np.array([.25,.65,.10],np.float32); good=d[:,:,3]>100
  if good.any() and not good.all():
   near=distance_transform_edt(~good,return_distances=False,return_indices=True);lum=lum[tuple(near)]
  if name=='jacket':
   low=cv2.GaussianBlur(lum,(0,0),5); val=22+np.minimum(low,80)*.24+np.clip(lum-low,-14,14)*.45+weave
  elif name=='pants':val=17+lum*.15+weave
  else:val=14+np.minimum(lum,120)*.33+weave
  return np.stack((val*.94,val*.97,val*1.04),-1)
 edge=np.minimum(U,1-U); hem=np.minimum(V,1-V); seam=np.exp(-((edge-.022)/.006)**2)*4-np.exp(-((edge-.009)/.005)**2)*5; stitch=1.5*np.exp(-((edge-.035)/.003)**2)*(.5+.5*np.cos(V*850)); border=seam+stitch
 if name in ('cape','panel','lining','sash'):
  freq={'cape':4.7,'panel':5,'lining':5,'sash':1.2}[name]; phase=2*np.pi*(freq*U+.14*V+.065*np.sin(V*6)); fold=np.sin(phase); ridge=np.maximum(0,np.cos(phase+.55))**4; shadow=np.maximum(0,-fold)**2; gather=(.35+.65*V) if name!='sash' else np.ones_like(V)
  if name=='panel': val=25+gather*(9*ridge-10*shadow)+border+weave; return np.stack((val*.94,val*.97,val*1.05),-1)
  base=91 if name in ('cape','sash') else 54; val=base+gather*(36*ridge-41*shadow)+border*2+weave*1.4-9*np.exp(-V*12); return np.stack((val*1.23,val*.125+3,val*.31+2),-1)
 if name in ('collar','waist'):
  val=28+5*np.cos(2*np.pi*U)-5*np.exp(-hem*35)+border+weave; return np.stack((val*.94,val*.97,val*1.05),-1)
 if name=='metal':
  val=125+85*np.maximum(0,np.cos(2*np.pi*(U+.12*V)))**7-34*np.maximum(0,-np.cos(2*np.pi*U));return np.stack((val*.96,val,val*1.04),-1)
 if name=='gem':
  val=97+64*np.maximum(0,np.sin(2*np.pi*U)*np.sin(np.pi*V))+25*np.cos(6*np.pi*U+5*V);return np.stack((val*1.25,val*.10,val*.23),-1)
 val=21+5*np.cos(2*np.pi*U)+weave;return np.stack((val,val,val*1.04),-1)

def atlas(W,H,src,bounds):
 im=np.zeros((H,W,3),np.uint8); mat=np.zeros((H,W),np.uint8)
 for name,(a,c,d,e) in TILES.items():
  x0,x1,y0,y1=round(a*W),round(c*W),round(d*H),round(e*H); tile=tile_color(name,x1-x0,y1-y0,src,bounds); im[y0:y1,x0:x1]=np.clip(tile,0,255).astype('u1');mat[y0:y1,x0:x1]= {'metal':4,'gem':5,'boots':3,'gloveL':3,'gloveR':3,'laces':3,'cape':2,'sash':2,'lining':2}.get(name,1)
 return im,mat

def commands(op):
 op=op.ravel().astype('u2'); changes=np.r_[0,np.flatnonzero(op[1:]!=op[:-1])+1,len(op)]; return np.array([(min(16383,z-i)<<2)|int(op[a]) for a,z in zip(changes[:-1],changes[1:]) for i in range(a,z,16383)],'<u2').tobytes()

def blocks(im):
 H,W=im.shape[:2]; return im.reshape(H//4,4,W//4,4,*im.shape[2:]).swapaxes(1,2).reshape(-1,16,*im.shape[2:])

def bc_color(p):
 lum=p@np.array([.25,.65,.10],np.float32); lo=p[np.arange(len(p)),lum.argmin(1)]; hi=p[np.arange(len(p)),lum.argmax(1)]; c0=b.pack565(hi);c1=b.pack565(lo); q0=b.rgb565(c0);q1=b.rgb565(c1); pal=np.stack((q0,q1,(2*q0+q1)//3,(q0+2*q1)//3),1).astype('f4'); ix=((p[:,:,None,:]-pal[:,None,:,:])**2).sum(3).argmin(2).astype('u4'); idx=np.bitwise_or.reduce(ix<<np.arange(0,32,2,dtype='u4'),axis=1); return np.c_[c0,c1].astype('<u2').tobytes(),idx.astype('<u4').tobytes()

def encode(header,im,mat,spec=False):
 W,H,n=S.unpack_from('<HHI',header,8); ns=6 if spec else 5; off=np.zeros((n,ns),'<u4'); streams=[[] for _ in range(ns)]
 for i in range(n):
  w,h=max(4,W>>i),max(4,H>>i); image=cv2.resize(im,(w,h),interpolation=cv2.INTER_AREA if w<im.shape[1] else cv2.INTER_LINEAR); mask=cv2.resize((mat>0).astype('f4'),(w,h),interpolation=cv2.INTER_AREA)>0; m=cv2.resize(mat,(w,h),interpolation=cv2.INTER_NEAREST); mb=blocks(mask).any(1); op=mb.astype('u2')*(1 if spec else 2); data=[commands(op)]
  if spec:
   v=np.take(np.array([0,5,17,10,75,38],dtype='u1'),m); q=np.stack((v,v,v),-1); pp=blocks(q)[mb].astype('f4')
   a,c=bc_color(pp); k=mb.sum();data.extend([a,c,bytes([1,0])*k,bytes(6*k),bytes(16*k)])
  else:
   pp=blocks(image)
   if i>=4:
    valid=mask & (image.max(2)>0)
    if valid.any() and not valid.all():
     near=distance_transform_edt(~valid,return_distances=False,return_indices=True); image=image[tuple(near)];pp=blocks(image)
   ca=[];ci=[]; selected=np.flatnonzero(mb)
   for st in range(0,len(selected),32768):
    a,c=bc_color(pp[selected[st:st+32768]].astype('f4'));ca.append(a);ci.append(c)
   data.extend([b''.join(ca),b''.join(ci),b'',b''])
  for j,d in enumerate(data):streams[j].append(d)
 cur=16+n*ns*4
 for j in range(ns):
  for i in range(n):off[i,j]=cur;cur+=len(streams[j][i])
 return header[:16]+off.tobytes()+b''.join(b''.join(x) for x in streams)

def run(donor,v3):
 ds=b.unpack(donor); es=b.unpack(v3); mesh=max((a for x,a in ds if x[0]==0x15a1849),key=len); model=r.Model(mesh); bounds={}
 for name in set(LABEL.values()):
  q=model.u[np.isin(model.labels,[k for k,v in LABEL.items() if v==name])];bounds[name]=(q.min(0)-.002,q.max(0)+.002)
 src=pv.decode(next(a for x,a in ds if x[0]==0x3453cf95),1); im,mat=atlas(4096,8192,src,bounds); print('atlas generated',flush=True)
 out=bytearray(v3[:96]); index=[]
 for (x,a),(dx,da) in zip(es,ds):
  assert x[0]==dx[0]
  if x[0]==0x15a1849:a=rewrite(da,a,model,bounds) if len(da)>100000 else disable_old(a)
  if x[0]==0x3453cf95:a=encode(a,im,mat);print('diffuse encoded',flush=True)
  if x[0]==0xba856c78:a=encode(a,im,mat,True);print('spec encoded',flush=True)
  x=x.copy(); z=zlib.compress(a,8);x[4]=len(out);x[5]=len(z)|0x80000000;x[6]=len(a);out.extend(z);index.append(x)
 at=len(out);out.extend(S.pack('<I',0));out.extend(b''.join(S.pack('<8I',*x) for x in index));S.pack_into('<I',out,64,at);assert len(b.unpack(out))==11;return bytes(out)
if __name__=='__main__':
 a,c,o=map(Path,sys.argv[1:4]);o.write_bytes(run(a.read_bytes(),c.read_bytes()))
