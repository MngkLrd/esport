"""Decode TS4 RLE2 diffuse textures and render an offline inspection preview."""
import sys,struct as S
from pathlib import Path
import numpy as np, cv2
from PIL import Image
from numba import njit
import build as b

def decode(raw, level=1):
    w,h,n=S.unpack_from('<HHI',raw,8); w=max(4,w>>level); h=max(4,h>>level)
    off=np.frombuffer(raw,'<u4',count=n*5,offset=16).reshape(n,5)
    start=int(off[level,0]); end=int(off[level+1,0] if level+1<n else off[0,1]); cmd=np.frombuffer(raw,'<u2',count=(end-start)//2,offset=start)
    ops=np.repeat(cmd%4,cmd//4); assert len(ops)==w*h//16
    ids=np.flatnonzero(ops); partial=np.flatnonzero(ops==1); assert not np.any(ops==3)
    blocks=np.zeros((len(ops),16),np.uint8)
    blocks[ids,8:12]=np.frombuffer(raw,np.uint8,count=len(ids)*4,offset=int(off[level,1])).reshape(-1,4)
    blocks[ids,12:16]=np.frombuffer(raw,np.uint8,count=len(ids)*4,offset=int(off[level,2])).reshape(-1,4)
    blocks[ops==2,:2]=255
    blocks[partial,:2]=np.frombuffer(raw,np.uint8,count=len(partial)*2,offset=int(off[level,3])).reshape(-1,2)
    blocks[partial,2:8]=np.frombuffer(raw,np.uint8,count=len(partial)*6,offset=int(off[level,4])).reshape(-1,6)
    import io
    head=b'DDS '+S.pack('<7I',124,0x81007,h,w,len(blocks)*16,0,1)+bytes(44)+S.pack('<II4s5I',32,4,b'DXT5',0,0,0,0,0)+S.pack('<5I',0x1000,0,0,0,0)
    return np.asarray(Image.open(io.BytesIO(head+blocks.tobytes())).convert('RGBA')).copy()

def normals(raw):
    k=68+S.unpack_from('<I',raw,64)[0]; _,_,nv,nf=S.unpack_from('<4I',raw,k)
    ds=[S.unpack_from('<IIB',raw,k+16+9*i) for i in range(nf)]; v=k+16+9*nf
    return np.ndarray((nv,3),'<f4',buffer=raw,offset=v+12,strides=(sum(d[2] for d in ds),4))

@njit(cache=True)
def raster(p,uv,n,f,tex,canvas,depth):
    H,W=depth.shape; th,tw=tex.shape[:2]
    for tri in f:
        i,j,k=tri; a=p[i]; b=p[j]; c=p[k]
        denom=(b[1]-c[1])*(a[0]-c[0])+(c[0]-b[0])*(a[1]-c[1])
        if abs(denom)<1e-8:continue
        for y in range(max(0,int(np.floor(min(a[1],b[1],c[1])))),min(H,int(np.ceil(max(a[1],b[1],c[1])))+1)):
            for x in range(max(0,int(np.floor(min(a[0],b[0],c[0])))),min(W,int(np.ceil(max(a[0],b[0],c[0])))+1)):
                s=((b[1]-c[1])*(x+.5-c[0])+(c[0]-b[0])*(y+.5-c[1]))/denom
                t=((c[1]-a[1])*(x+.5-c[0])+(a[0]-c[0])*(y+.5-c[1]))/denom; r=1-s-t
                if min(s,t,r)<-1e-6:continue
                z=s*a[2]+t*b[2]+r*c[2]
                if z<=depth[y,x]:continue
                u=(s*uv[i,0]+t*uv[j,0]+r*uv[k,0])*tw-.5; v=(s*uv[i,1]+t*uv[j,1]+r*uv[k,1])*th-.5
                u=max(0.,min(tw-1.001,u)); v=max(0.,min(th-1.001,v)); ix=int(u); iy=int(v); dx=u-ix; dy=v-iy
                rgba=(tex[iy,ix]*(1-dx)+tex[iy,ix+1]*dx)*(1-dy)+(tex[iy+1,ix]*(1-dx)+tex[iy+1,ix+1]*dx)*dy
                if rgba[3]<100:continue
                normal=s*n[i]+t*n[j]+r*n[k]; normal/=max(1e-8,np.sqrt((normal*normal).sum()))
                light=.64+.46*max(0.,normal[0]*-.36+normal[1]*.45+normal[2]*.817); rim=.10*max(0.,normal[0]*.85+normal[1]*.2+normal[2]*.49)
                for m in range(3):canvas[y,x,m]=min(255,rgba[m]*light+rim*28+5)
                depth[y,x]=z

def render(pkg,out):
    es=b.unpack(Path(pkg).read_bytes()); meshes=sorted([a for x,a in es if x[0]==0x15a1849],key=len,reverse=True); tex=decode(next(a for x,a in es if x[0]==0x3453cf95),1)
    views=[]; W,H=1000,1300
    for angle in [0, np.pi, np.pi/4]:
        ca,sa=np.cos(angle),np.sin(angle); R=np.array([[ca,0,-sa],[0,1,0],[sa,0,ca]])
        img=np.empty((H,W,3),np.uint8); img[:]=[205,205,208]; depth=np.full((H,W),-np.inf)
        for mesh in [meshes[0],max([a for a in meshes if len(a)<100000],key=len)]:
            p,uv,f=b.geom(mesh); p=p@R.T; n=normals(mesh)@R.T; p[:,0]=p[:,0]*680+W/2;p[:,1]=H-85-p[:,1]*680
            raster(p,uv,n,f,tex,img,depth)
        views.append(cv2.resize(img,(W//2,H//2),interpolation=cv2.INTER_AREA))
    Image.fromarray(np.concatenate(views,axis=1)).save(out)
if __name__=='__main__':render(*sys.argv[1:])
