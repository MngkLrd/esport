"""Crimson v3: actual layered GEOM surfaces + procedural diffuse atlas.
Requires numpy, scipy, opencv-python. Run with the original MINIWA donor.
Experimental GEOM14 writer: no Sims 4 runtime validation.
"""
import sys, struct as S
from pathlib import Path
import numpy as np
from scipy.spatial import cKDTree
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
import build as base

# Dedicated UV islands in unused donor atlas space. Coordinates are normalized.
ZONES={'cloth':(.405,.50,.53,.675),'red':(.505,.60,.53,.675),'metal':(.605,.69,.53,.675),
       'gem':(.405,.50,.695,.79),'leather':(.505,.60,.695,.79),'lining':(.605,.69,.695,.79)}
# Avoid original chain UV island (.70-.82, .52-.63). All retained geometry is remapped.
def uvzone(name,uv):
    a,b,c,d=ZONES[name]; q=np.clip(uv,0,1)
    return np.column_stack((a+.004+(b-a-.008)*q[:,0],c+.004+(d-c-.008)*q[:,1]))

def layout(a):
    k=68+S.unpack_from('<I',a,64)[0]; nv,nf=S.unpack_from('<II',a,k+8); v=k+16+9*nf
    assert sum(S.unpack_from('<IIB',a,k+16+9*i)[2] for i in range(nf))==64
    e=v+nv*64; count=S.unpack_from('<I',a,e+5)[0]; return k,v,e,e+9+count*2

def components(p,f):
    _,iv=np.unique(np.round(p,5),axis=0,return_inverse=True); ff=iv[f]; n=iv.max()+1
    g=coo_matrix((np.ones(ff.size),(ff.ravel(),np.roll(ff,1,axis=1).ravel())),shape=(n,n))
    _,l=connected_components(g,directed=False); return l[iv]

class Model:
    def __init__(self,raw):
        self.p,self.u,self.f=base.geom(raw); self.labels=components(self.p,self.f)
        # Donor-specific connected components, checked by dimensions and UV bounds.
        self.keep={3:'cloth',42:'cloth',49:'leather',188:'leather',0:'leather',332:'leather'}
        assert (self.labels==3).sum()>4000 and (self.labels==42).sum()>1000
        self.tree=cKDTree(np.c_[self.p,self.u*.35]); self.parts=[]
        jacket=self.p[self.labels==3]; front=jacket[(jacket[:,2]>.015)&(abs(jacket[:,0])<.28)]
        self.front=cKDTree(front[:,:2]); self.front_z=front[:,2]
        self.create()
    def depth(self,x,y):
        q=np.c_[np.ravel(x),np.ravel(y)]; dist,i=self.front.query(q,k=8)
        w=1/(dist+.006)**2; return (np.sum(self.front_z[i]*w,axis=1)/w.sum(1)).reshape(np.shape(x))
    def grid(self,name,nu,nv,fn,material,reverse=False):
        u,v=np.meshgrid(np.linspace(0,1,nu),np.linspace(0,1,nv)); p=np.asarray(fn(u,v)).reshape(3,-1).T
        # continuous analytical surface; smooth normals from neighboring grid samples
        g=p.reshape(nv,nu,3); du=np.gradient(g,axis=1); dv=np.gradient(g,axis=0); n=np.cross(du,dv)
        if reverse:n=-n
        n/=np.maximum(np.linalg.norm(n,axis=2,keepdims=True),1e-8); t=du/np.maximum(np.linalg.norm(du,axis=2,keepdims=True),1e-8)
        a=(np.arange(nv-1)[:,None]*nu+np.arange(nu-1)).ravel(); f=np.vstack((np.c_[a,a+1,a+nu],np.c_[a+1,a+nu+1,a+nu]));
        if reverse:f=f[:,::-1]
        self.parts.append((name,p,n.reshape(-1,3),t.reshape(-1,3),uvzone(material,np.c_[u.ravel(),v.ravel()]),f))
    def tube(self,name,path,r=.003,material='metal',sides=8):
        path=np.asarray(path); tangent=np.gradient(path,axis=0); tangent/=np.maximum(np.linalg.norm(tangent,axis=1,keepdims=True),1e-8)
        a=np.cross(tangent,[0,0,1]); bad=np.linalg.norm(a,axis=1)<.01; a[bad]=np.cross(tangent[bad],[0,1,0]); a/=np.maximum(np.linalg.norm(a,axis=1,keepdims=True),1e-8); b=np.cross(tangent,a)
        def fn(u,v):
            theta=2*np.pi*u; return (path[:,None,:]+r*(np.cos(theta)[...,None]*a[:,None,:]+np.sin(theta)[...,None]*b[:,None,:])).transpose(2,0,1)
        self.grid(name,sides+1,len(path),fn,material)
    def gem(self,name,center,rx,ry,rz,material='gem'):
        x,y,z=center
        self.grid(name,13,9,lambda u,v:[x+rx*np.cos(2*np.pi*u)*np.sin(np.pi*v),y+ry*np.cos(np.pi*v),z+rz*np.sin(2*np.pi*u)*np.sin(np.pi*v)],material,True)
    def chain(self,name,a,b,sag,count):
        a,b=np.array(a),np.array(b); t=np.linspace(0,1,count); centers=a+(b-a)*t[:,None]; centers[:,1]-=sag*4*t*(1-t)
        centers[:,2]=np.maximum(centers[:,2],self.depth(centers[:,0],centers[:,1])+.025)
        for i,c in enumerate(centers):
            d=centers[min(i+1,count-1)]-centers[max(0,i-1)]; d/=np.linalg.norm(d); side=np.cross(d,[0,0,1]); side/=max(np.linalg.norm(side),1e-8)
            if i%2:side=(side+np.array([0,0,1]))/np.sqrt(2)
            t=np.linspace(0,2*np.pi,13); path=c+np.cos(t)[:,None]*d*.009+np.sin(t)[:,None]*side*.0045
            self.tube(name,path,.0015,sides=5)
    def create(self):
        # Standing collar with front opening and rounded rim.
        def collar(u,v):
            a=.10+(2*np.pi-.20)*u; r=.069-.010*v; return [r*np.sin(a),1.575+.086*v+.005*np.cos(a),r*.92*np.cos(a)-.005]
        self.grid('standing collar',49,12,collar,'cloth')
        def waist(u,v):
            a=2*np.pi*u; rx=.153-.015*np.sin(np.pi*v); rz=.115-.008*np.sin(np.pi*v); return [rx*np.sin(a),1.135+.135*v,rz*np.cos(a)+.012]
        self.grid('tailored waist bridge',65,15,waist,'cloth')
        # Sash is a real raised ribbon, not painted onto the jacket.
        def sash(u,v):
            taper=.75+.25*np.sin(np.pi*v); x=-.13+.312*v+(.5-u)*.071*taper; y=1.23+.307*v+(u-.5)*.064*taper
            z=self.depth(x,y)+.010+.005*np.sin(np.pi*u); return [x,y,z]
        self.grid('crimson sash',13,56,sash,'red',True)
        # Front asymmetric drape and reverse lining, wrapping left hip/back.
        def skirt(u,v,inner=False):
            a=.12+4.40*u; hem=.82-.48*np.sin(np.pi*u)**.85+.08*np.cos(2*np.pi*u)
            y=1.205+(hem-1.205)*v; fold=(.004+.019*v)*np.sin(2*np.pi*(5*u+.18*v)); rx=.15+.085*v+fold; rz=.12+.08*v+fold
            if inner:rx-=.003;rz-=.003
            return [-rx*np.sin(a),y,rz*np.cos(a)-.01]
        self.grid('black asymmetric front panel',47,40,skirt,'cloth')
        self.grid('red panel lining',47,40,lambda u,v:skirt(u,v,True),'lining',True)
        # Shoulder cape: broadens from one shoulder, with curved hem and long folds.
        def cape(u,v,inside=False):
            topx=.135+.105*u; topz=-.09+.145*u
            bx=-.065+.415*u; bz=-.307+.045*u
            fold=(.003+.025*v)*np.sin(2*np.pi*(4.7*u+.14*v))
            x=topx*(1-v)+bx*v+.035*np.sin(np.pi*v)+fold*.38
            z=topz*(1-v)+bz*v+fold-.10*np.sin(np.pi*v)**.8; y=1.555-(1.42-.065*np.cos(np.pi*u))*v-.025*np.sin(np.pi*u)
            if inside:z+=.003
            return [x,y,z]
        self.grid('crimson shoulder cape',51,48,cape,'red')
        self.grid('cape reverse',51,48,lambda u,v:cape(u,v,True),'red',True)
        # Jewelry: real interlocking links, gemstone settings and collar clasp.
        a=(-.13,1.235,.14); b=(.175,1.525,.16)
        self.chain('chest chain upper',a,b,.05,30); self.chain('chest chain lower',a,b,.103,32)
        for y in [1.32,1.39,1.46,1.53]:
            x=-.025; z=float(self.depth(np.array(x),np.array(y)))+.015
            self.gem('silver button setting',(x,y,z),.009,.009,.004,'metal'); self.gem('ruby button',(x,y,z+.004),.0055,.006,.003)
        self.tube('collar clasp',[[ -.013,1.63,.068],[0,1.63,.074],[.013,1.63,.068]],.003)
        # Stylized dragon: curved body, horned head, paired wing ribs and red gem.
        c=np.array([.185,1.545,.115]); self.gem('dragon ruby',c+[0,-.013,.018],.014,.021,.009)
        t=np.linspace(0,1,19); self.tube('dragon body',c+np.c_[.013*np.sin(2*np.pi*t),-.039+.080*t,.019+.003*np.sin(np.pi*t)],.0045)
        self.gem('dragon head',c+[0,.043,.018],.011,.008,.007,'metal')
        for sign in [-1,1]:
            self.tube('dragon horn',c+np.array([[sign*.004,.045,.02],[sign*.010,.061,.019],[sign*.015,.066,.014]]),.0025)
            # fan wing membrane, with raised curved ribs
            def wing(u,v):
                x=sign*(.007+v*(.052-.012*u)); y=.025+v*(.025-.073*u)+.014*np.sin(np.pi*v); z=.014+.013*np.sin(np.pi*v)*(1-.4*u)
                return [c[0]+x,c[1]+y,c[2]+z]
            self.grid('dragon wing',10,10,wing,'metal',sign<0)
            for k in [0,.5,1]:
                v=np.linspace(0,1,12); self.tube('wing rib',np.array(wing(np.full_like(v,k),v)).T,.0018)
        self.gem('hip setting',(.125,1.06,.124),.014,.019,.005,'metal'); self.gem('hip ruby',(.125,1.06,.130),.008,.013,.006)
        # Two lace columns and crossing laces follow the donor boots.
        for side,lab in [(-1,49),(1,188)]:
            bp=self.p[self.labels==lab]; bp=bp[bp[:,2]>.015]; tree=cKDTree(bp[:,:2])
            for i in range(9):
                y=.20+.035*i; x=side*.09; q=np.linspace(0,1,7)
                for flip in [-1,1]:
                    xx=x+flip*(q-.5)*.045; yy=y+.024*q; z=bp[tree.query(np.c_[xx,yy])[1],2]+.003
                    self.tube('boot laces',np.c_[xx,yy,z],.0018,'leather',5)
        # hip chain kept clear of leg front
        for i in range(13):
            t=i/12; x=.047+.12*t; y=1.07-.065*np.sin(np.pi*t); z=.135; q=np.linspace(0,2*np.pi,13)
            self.tube('hip links',np.c_[x+.006*np.cos(q),y+.009*np.sin(q),z+.003*(i%2)*np.cos(q)],.0014,sides=5)
    def rewrite(self,raw):
        p,u,f=base.geom(raw); k,v,e,tail=layout(raw); nv=len(p); rec=np.frombuffer(raw,np.uint8,count=nv*64,offset=v).reshape(nv,64).copy()
        labels=self.labels if nv==len(self.p) else self.labels[self.tree.query(np.c_[p,u*.35])[1]]
        keep=np.isin(labels,list(self.keep)); valid=keep[f].all(1); f0=f[valid].copy(); assert len(f0)>1000
        # Smooth welded retained cloth, leaving shoes and hands unchanged. Preserve seam duplicates.
        pos=np.ndarray((nv,3),'<f4',buffer=rec,offset=0,strides=(64,4)); norm=np.ndarray((nv,3),'<f4',buffer=rec,offset=12,strides=(64,4)); uv=np.ndarray((nv,2),'<f4',buffer=rec,offset=24,strides=(64,4))
        ids=np.flatnonzero(keep); _,first,iv=np.unique(np.round(p[ids],5),axis=0,return_index=True,return_inverse=True); lookup=np.full(nv,-1);lookup[ids]=iv; wf=lookup[f0]; wp=p[ids[first]].copy(); edges=np.unique(np.sort(np.vstack((wf[:,[0,1]],wf[:,[1,2]],wf[:,[2,0]])),axis=1),axis=0); edges=edges[edges[:,0]!=edges[:,1]]; ee=np.vstack((edges,edges[:,::-1])); deg=np.bincount(ee[:,0],minlength=len(wp)); sm=np.isin(labels[ids[first]],[3,42]) & (deg>2)
        for _ in range(7):
            sums=np.zeros_like(wp);np.add.at(sums,ee[:,0],wp[ee[:,1]]); avg=sums/np.maximum(deg[:,None],1); wp[sm]+=.26*(avg[sm]-wp[sm]);
        pos[ids]=wp[iv]
        fn=np.cross(wp[wf[:,1]]-wp[wf[:,0]],wp[wf[:,2]]-wp[wf[:,0]]); vn=np.zeros_like(wp)
        for j in range(3):np.add.at(vn,wf[:,j],fn)
        vn/=np.maximum(np.linalg.norm(vn,axis=1,keepdims=True),1e-8); nold=norm[ids].copy(); nn=vn[iv]; nn*=np.where((nn*nold).sum(1)<0,-1,1)[:,None]; blend=np.isin(labels[ids],[3,42]); norm[ids[blend]]=nn[blend]
        for label,mat in self.keep.items():
            m=labels==label; q=u[m]; q=(q-q.min(0))/np.maximum(q.max(0)-q.min(0),1e-7) if len(q) else q; uv[m]=uvzone(mat,q)
        # Copy nearest original vertex's UV1, bone palette indices/weights and flags;
        # new normals/tangents/UV0 are explicitly authored. Original seam/morph records retained.
        donor_tree=cKDTree(p); recs=[rec]; faces=[f0]; offset=nv
        for name,points,n,t,uvs,ff in self.parts:
            nearest=donor_tree.query(points)[1]; r=rec[nearest].copy();
            for off,arr in [(0,points),(12,n),(24,uvs),(52,t)]:
                np.ndarray(arr.shape,'<f4',buffer=r,offset=off,strides=(64,4))[:]=arr
            recs.append(r);faces.append(ff+offset);offset+=len(r)
        assert offset<65536,offset
        ff=np.concatenate(faces).astype('<u2'); body=np.concatenate(recs).tobytes(); out=bytearray(raw[:v]+body+raw[e:e+5]+S.pack('<I',ff.size)+ff.tobytes()+raw[tail:]); delta=len(out)-len(raw)
        S.pack_into('<I',out,k+8,offset)
        for off in [40,52]:S.pack_into('<I',out,off,S.unpack_from('<I',raw,off)[0]+delta)
        pp,uu,ff2=base.geom(out); assert len(pp)==offset and len(ff2)==len(ff) and np.isfinite(pp).all(); assert S.unpack_from('<I',out,52)[0]+56==len(out)-36
        print('GEOM',nv,'->',offset,'verts;',len(f),'->',len(ff),'faces',flush=True)
        return bytes(out)

def texture(raw,mesh):
    # Full RLE2 re-encode. All unassigned UV regions transparent; each material island opaque.
    w,h,n=S.unpack_from('<HHI',raw,8); streams=[[] for _ in range(5)]; offsets=np.zeros((n,5),dtype='<u4')
    colors={'cloth':(24,25,30),'red':(105,12,32),'metal':(179,185,194),'gem':(165,13,34),'leather':(27,28,31),'lining':(55,8,19)}
    for i in range(n):
        bw,bh=max(1,(w>>i)//4),max(1,(h>>i)//4); xx=(np.arange(bw)+.5)/bw; yy=(np.arange(bh)+.5)/bh; X,Y=np.meshgrid(xx,yy); mask=np.zeros((bh,bw),bool); rgb=np.zeros((bh,bw,3),float)
        for name,(a,b,c,d) in ZONES.items():
            sel=(X>=a)&(X<=b)&(Y>=c)&(Y<=d); U=(X[sel]-a)/(b-a);V=(Y[sel]-c)/(d-c); col=np.asarray(colors[name]);
            if name in ('red','lining'): val=1+.09*np.sin(2*np.pi*(3*U+.15*V))+.035*np.cos(2*np.pi*V)
            elif name=='metal':val=.90+.18*np.sin(np.pi*U)+.04*np.cos(2*np.pi*V)
            elif name=='gem':val=.8+.30*np.sin(np.pi*U)*np.sin(np.pi*V)
            else:val=1+.075*np.sin(2*np.pi*U)+.035*np.cos(6*np.pi*V)+.022*np.sin(199*U+123*V)
            rgb[sel]=col*val[:,None];mask|=sel
        # keep final coarse mips nonempty where a material might otherwise disappear
        if i>=8 and not mask.any():mask[:]=True;rgb[:]=[65,16,29]
        op=(mask.ravel()*2).astype(np.uint16); changes=np.r_[0,np.flatnonzero(op[1:]!=op[:-1])+1,len(op)]; cmds=[]
        for a,b in zip(changes[:-1],changes[1:]):
            for start in range(a,b,16383):cmds.append((min(16383,b-start)<<2)|int(op[a]))
        col=rgb.reshape(-1,3)[op==2]; c0=base.pack565(col*1.025);c1=base.pack565(col*.975);ends=np.c_[c0,c1].astype('<u2').tobytes(); indices=np.full(len(col),0xaaaaaaaa,dtype='<u4').tobytes()
        for j,data in enumerate((np.asarray(cmds,dtype='<u2').tobytes(),ends,indices,b'',b'')):streams[j].append(data)
    cur=16+n*20
    for j in range(5):
        for i in range(n):offsets[i,j]=cur;cur+=len(streams[j][i])
    return raw[:16]+offsets.tobytes()+b''.join(b''.join(s) for s in streams)

def build(src):
    es=base.unpack(src); mesh=max((a for x,a in es if x[0]==0x15a1849),key=len); model=Model(mesh); print('new geometry:',sum(len(p[1]) for p in model.parts),'vertices',len(model.parts),'surfaces',flush=True)
    base.recolor=texture;base.deform=model.rewrite;return base.build(src,'crimson')

if __name__=='__main__':
    src,out=map(Path,sys.argv[1:3]); assert src.resolve()!=out.resolve(); out.write_bytes(build(src.read_bytes()))
