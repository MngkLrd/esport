"""V2: continuous coat deformation, transformed normals, softer material masks.
Run with the original donor, not v1. Requires build.py, numpy and opencv-python.
"""
import sys,struct as S
from pathlib import Path
import numpy as np, cv2
import build as base

def smoothstep(x):
    x=np.clip(x,0,1); return x*x*(3-2*x)

def masks(a,w,h):
    xyz,uv,f=base.geom(a); t=np.concatenate((xyz,uv),axis=1)[f]; c=t.mean(1)
    sash=np.zeros((h,w),np.uint8); cape=sash.copy()
    candidates=(c[:,2]>.015)&(abs(c[:,0])<.32)&(c[:,1]>1.12)&(c[:,1]<1.66)&(c[:,3]<.38)&(c[:,4]>.61)&(c[:,4]<.71)
    for tri in t[candidates]:
        q=tri
        for fn in (lambda q:q[:,1]-1.20,lambda q:1.62-q[:,1],lambda q:q[:,1]-1.40-.98*q[:,0]+.062,lambda q:1.40+.98*q[:,0]+.062-q[:,1]):
            q=base.clip(q,fn(q))
            if len(q)<3:break
        if len(q)>=3:cv2.fillConvexPoly(sash,np.rint(q[:,3:5]*[w,h]*16).astype(np.int32),255,shift=4)
    coat=(c[:,3]<.38)&(c[:,4]>.705)&(c[:,4]<.805)&(c[:,1]<1.19)&(c[:,1]>.22)
    for tri in t[coat]:
        q=base.clip(tri,tri[:,0]-.025)
        if len(q)>=3:cv2.fillConvexPoly(cape,np.rint(q[:,3:5]*[w,h]*16).astype(np.int32),255,shift=4)
    kernel=cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(5,5))
    def finish(m):
        return cv2.GaussianBlur(cv2.dilate(cv2.morphologyEx(m,cv2.MORPH_CLOSE,kernel),np.ones((3,3),np.uint8)),(3,3),.65)
    return finish(sash),finish(cape)

def recolor(raw,mesh):
    assert raw[:8]==b'DXT5RLE2'; w,h,n=S.unpack_from('<HHI',raw,8)
    off=np.frombuffer(raw,'<u4',count=n*5,offset=16).reshape(n,5)
    sash,cape=masks(mesh,w//2,h//2); out=bytearray(raw)
    for i in range(n):
        bw,bh=max(1,(w>>i)//4),max(1,(h>>i)//4)
        start=int(off[i,0]); end=int(off[i+1,0] if i+1<n else off[0,1]); cmd=np.frombuffer(raw,'<u2',count=(end-start)//2,offset=start)
        ops=np.repeat(cmd%4,cmd//4); assert len(ops)==bw*bh and not np.any(ops==3)
        ids=np.flatnonzero(ops); start=int(off[i,1]); cols=np.frombuffer(raw,'<u2',count=2*len(ids),offset=start).reshape(-1,2)
        rgb=base.rgb565(cols).astype(float); lum=rgb@np.array([.25,.65,.10]); x=(ids%bw+.5)/bw; y=(ids//bw+.5)/bh
        pants=(x<.18)&(y>.52)&(y<.615)
        cloth=((x<.38)&(y>.61)&(y<.805))|pants
        neutral=np.stack((lum*.62+6,lum*.65+6,lum*.70+7),-1)
        rgb[cloth]=neutral[cloth]
        silver=(rgb[...,0]>rgb[...,2]+12)&(rgb[...,1]>rgb[...,2]+7)&(lum>35)&(abs(rgb[...,0]-rgb[...,1])<55)
        rgb=np.where(silver[...,None],np.stack((lum*.88,lum*.90,lum*.94),-1),rgb)
        rgb[pants]=np.stack((lum[pants]*.12+9,lum[pants]*.13+9,lum[pants]*.15+11),-1)
        coverage=np.maximum(cv2.resize(sash,(bw,bh),interpolation=cv2.INTER_AREA).ravel()[ids],cv2.resize(cape,(bw,bh),interpolation=cv2.INTER_AREA).ravel()[ids])/255.
        red=np.stack((57+lum*.46,9+lum*.11,21+lum*.18),-1)
        rgb=rgb*(1-coverage[:,None,None])+red*coverage[:,None,None]
        out[start:start+4*len(ids)]=base.pack565(rgb).astype('<u2').tobytes()
    return bytes(out)

def deform(raw):
    a=bytearray(raw); p,uv,_=base.geom(a); x,y,z=p.T.copy()
    k=68+S.unpack_from('<I',a,64)[0]; _,_,nv,nf=S.unpack_from('<4I',a,k)
    ds=[S.unpack_from('<IIB',a,k+16+9*i) for i in range(nf)]; v=k+16+9*nf; stride=sum(d[2] for d in ds)
    n=np.ndarray((nv,3),'<f4',buffer=a,offset=v+12,strides=(stride,4))
    m=(uv[:,0]<.38)&(uv[:,1]>.705)&(uv[:,1]<.805)&(y<1.17)&(y>.22)
    _,inv=np.unique(np.rint(p*100000).astype(np.int32),axis=0,return_inverse=True)
    touched=np.zeros(inv.max()+1,bool); touched[inv[m]]=True; m=touched[inv]
    q=np.clip((1.17-y)/.89,0,1); t=smoothstep(q); tq=-6*q*(1-q)/.89
    s=np.tanh(x/.075); amp=-.015-.105*s; amp_x=-.105*(1-s*s)/.075
    p[m,1]+=amp[m]*t[m]
    ny=n[m,1]/(1+amp[m]*tq[m]); n[m,0]-=amp_x[m]*t[m]*ny; n[m,1]=ny
    n[m]/=np.maximum(np.linalg.norm(n[m],axis=1,keepdims=True),1e-8)
    return bytes(a)

def build(source):
    base.recolor=recolor; base.deform=deform
    return base.build(source,'crimson')

if __name__=='__main__':
    p=Path(sys.argv[1]); o=Path(sys.argv[2]); assert p.resolve()!=o.resolve()
    o.write_bytes(build(p.read_bytes())); print('Verified DBPF:',o)
