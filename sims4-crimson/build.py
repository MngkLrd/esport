"""Local TS4 DBPF 2.1 / GEOM14 / DXT5RLE2 experiment.
Requires numpy and opencv-python. Run: python build.py input.package output.package
Donor is not distributed. No game validation implied.
"""
import sys, struct as S, zlib, hashlib
from pathlib import Path
import numpy as np
import cv2

def unpack(b):
    assert b[:4]==b'DBPF' and S.unpack_from('<II',b,4)==(2,1)
    n,sz,idx=S.unpack_from('<I',b,36)[0],S.unpack_from('<I',b,44)[0],S.unpack_from('<I',b,64)[0]
    assert S.unpack_from('<I',b,idx)[0]==0 and sz==4+n*32
    out=[]
    for i in range(n):
        x=list(S.unpack_from('<8I',b,idx+4+i*32)); assert x[7]==0x15a42
        a=zlib.decompress(b[x[4]:x[4]+(x[5]&0x7fffffff)]); assert len(a)==x[6]
        out.append((x,a))
    return out

def geom(a):
    assert a[44:48]==b'GEOM' and S.unpack_from('<I',a,48)[0]==14
    k=68+S.unpack_from('<I',a,64)[0]
    _,_,nv,nf=S.unpack_from('<4I',a,k)
    ds=[S.unpack_from('<IIB',a,k+16+9*i) for i in range(nf)]
    assert ds[:3]==[(1,1,12),(2,1,12),(3,1,8)]
    v=k+16+9*nf; stride=sum(x[2] for x in ds); e=v+nv*stride
    assert a[e:e+5]==bytes([1,0,0,0,2])
    count=S.unpack_from('<I',a,e+5)[0]
    xyz=np.ndarray((nv,3),'<f4',buffer=a,offset=v,strides=(stride,4))
    uv=np.ndarray((nv,2),'<f4',buffer=a,offset=v+24,strides=(stride,4))
    faces=np.frombuffer(a,'<u2',count=count,offset=e+9).reshape(-1,3)
    assert faces.max()<nv
    return xyz,uv,faces

def clip(q, vals):
    out=[]
    for i in range(len(q)):
        j=(i+1)%len(q); a,b=vals[i],vals[j]
        if a>=0:out.append(q[i])
        if (a>=0)!=(b>=0):out.append(q[i]+(q[j]-q[i])*a/(a-b))
    return np.array(out)

def masks(a,w,h):
    xyz,uv,f=geom(a); t=np.concatenate((xyz,uv),axis=1)[f]; c=t.mean(1)
    sash=np.zeros((h,w),np.uint8); cape=sash.copy()
    candidates=(c[:,2]>.025)&(abs(c[:,0])<.27)&(c[:,1]>1.17)&(c[:,1]<1.63)
    for tri in t[candidates]:
        q=tri
        for fn in (lambda q:q[:,1]-1.20,lambda q:1.60-q[:,1],lambda q:q[:,1]-1.39-.95*q[:,0]+.055,lambda q:1.39+.95*q[:,0]+.055-q[:,1]):
            q=clip(q,fn(q))
            if len(q)<3:break
        if len(q)>=3:cv2.fillConvexPoly(sash,np.rint(q[:,3:5]*[w,h]).astype(np.int32),255)
    m=(c[:,3]<.38)&(c[:,4]>.705)&(c[:,4]<.805)&(c[:,1]<1.19)&(c[:,1]>.22)&(c[:,0]>.025)
    for q in t[m]:cv2.fillConvexPoly(cape,np.rint(q[:,3:5]*[w,h]).astype(np.int32),255)
    return cv2.dilate(sash,np.ones((3,3),np.uint8)),cv2.dilate(cape,np.ones((3,3),np.uint8))

def rgb565(v):
    v=v.astype(np.int32)
    return np.stack(((v>>11)*255//31,((v>>5)&63)*255//63,(v&31)*255//31),axis=-1)

def pack565(rgb):
    v=np.clip(rgb,0,255).astype(np.int32)
    return ((v[...,0]*31+127)//255<<11)|((v[...,1]*63+127)//255<<5)|((v[...,2]*31+127)//255)

def recolor(raw,mesh):
    assert raw[:8]==b'DXT5RLE2'; w,h,n=S.unpack_from('<HHI',raw,8)
    off=np.frombuffer(raw,'<u4',count=n*5,offset=16).reshape(n,5)
    sash,cape=masks(mesh,w//4,h//4); out=bytearray(raw)
    for i in range(n):
        bw,bh=max(1,(w>>i)//4),max(1,(h>>i)//4)
        start=int(off[i,0]); end=int(off[i+1,0] if i+1<n else off[0,1])
        cmd=np.frombuffer(raw,'<u2',count=(end-start)//2,offset=start)
        ops=np.repeat(cmd%4,cmd//4); assert len(ops)==bw*bh and not np.any(ops==3)
        ids=np.flatnonzero(ops); base=int(off[i,1]); cols=np.frombuffer(raw,'<u2',count=2*len(ids),offset=base).reshape(-1,2)
        rgb=rgb565(cols); lum=rgb@np.array([.25,.65,.10]); x=(ids%bw+.5)/bw; y=(ids//bw+.5)/bh
        pants=(x<.18)&(y>.52)&(y<.615)
        silver=(rgb[...,0]>rgb[...,2]+12)&(rgb[...,1]>rgb[...,2]+7)&(lum>35)&(abs(rgb[...,0]-rgb[...,1])<55)
        neutral=np.stack((lum*.83,lum*.86,lum*.92),-1)
        rgb=np.where(silver[...,None],neutral,rgb)
        rgb[pants]=np.stack((lum[pants]*.16+9,lum[pants]*.17+9,lum[pants]*.19+11),-1)
        sm=cv2.resize(sash,(bw,bh),interpolation=cv2.INTER_AREA).ravel()[ids]>65
        cm=cv2.resize(cape,(bw,bh),interpolation=cv2.INTER_AREA).ravel()[ids]>65
        red=sm|cm; l=lum[red]
        rgb[red]=np.stack((47+l*.62,6+l*.10,16+l*.17),-1)
        out[base:base+4*len(ids)]=pack565(rgb).astype('<u2').tobytes()
    return bytes(out)

def deform(raw):
    a=bytearray(raw); p,uv,_=geom(a); x,y,z=p.T
    m=(uv[:,0]<.38)&(uv[:,1]>.705)&(uv[:,1]<.805)&(y<1.17)&(y>.22)
    factor=np.clip((1.17-y)/.85,0,1)
    y[m]+=np.where(x[m]>.025,-.14,.11)*factor[m]
    return bytes(a)

def build(source,variant):
    entries=unpack(source); meshes=[a for x,a in entries if x[0]==0x015a1849]
    assert len(meshes)==6 and len(entries)==11
    mesh=max(meshes,key=len); mapping={}
    for x,_ in entries:
        old=S.pack('<II',x[3],x[2]); mapping[old]=hashlib.sha256(b'Crimson outfit v1'+variant.encode()+old).digest()[:8]
    data=bytearray(source[:96]); index=[]
    for x,raw in entries:
        if x[0]==0x3453cf95:raw=recolor(raw,mesh)
        if x[0]==0x015a1849 and len(raw)>100000:raw=deform(raw)
        if x[0] in (0x034aeecb,0xac16fbec,0x015a1849):
            for old,new in mapping.items():raw=raw.replace(old,new)
        if x[0]==0x034aeecb:raw=raw.replace('MINIWA'.encode('utf-16le'),'CRIMSN'.encode('utf-16le'))
        x=x.copy(); x[3],x[2]=S.unpack('<II',mapping[S.pack('<II',x[3],x[2])]); packed=zlib.compress(raw,9)
        x[4]=len(data); x[5]=len(packed)|0x80000000; x[6]=len(raw); data.extend(packed); index.append(x)
    idx=len(data); data.extend(S.pack('<I',0)); data.extend(b''.join(S.pack('<8I',*x) for x in index)); S.pack_into('<I',data,64,idx)
    result=bytes(data); assert len(unpack(result))==len(entries)
    return result

if __name__=='__main__':
    source=Path(sys.argv[1]).read_bytes(); output=Path(sys.argv[2]); assert output.resolve()!=Path(sys.argv[1]).resolve()
    output.write_bytes(build(source,'crimson')); print('DBPF round-trip verified:',output)
