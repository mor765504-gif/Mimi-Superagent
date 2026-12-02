"""Mimi V4.5 Continuous Sweep 05: flattened offline pixel reference.
Do not port synthetic route() into live Computer Use. Units CSS px, ms.
"""
import argparse, json, math, subprocess
from pathlib import Path
from functools import lru_cache
import numpy as np
from numba import njit, prange, set_num_threads
from PIL import Image
P=Path(__file__).resolve().parent
PARAM=json.loads((P/'parameters.json').read_text())
W,H=620,300
END=2400
BG=np.array([25,23,30],dtype=np.uint8)
N=8192
STEP=.125; XMIN=-368.;XMAX=68.;NX=int((XMAX-XMIN)/STEP)+1
TH=np.linspace(0,6*np.pi,24001)
PATH=np.column_stack([310+210*np.sin(TH),146+90*np.sin(2*TH+.28)])
ARC=np.r_[0,np.cumsum(np.linalg.norm(np.diff(PATH,axis=0),axis=1))]

def field(r,theme):
 pal=np.array(PARAM['palette'][theme],dtype=np.float64)/255
 a=.99*np.exp(-.5*(r/1.16)**2);b=.87*np.exp(-.5*(r/1.96)**2);c=.19*np.exp(-.5*(r/3.65)**2)
 weights=np.stack([a,b*(1-a),c*(1-a)*(1-b)],axis=-1)
 total=weights.sum(-1)
 alpha=total*np.clip((11-r)/2.5,0,1)
 # Same gamma-2.2 approximation as approved rest preview.
 rgb=np.maximum(0, np.einsum('...i,ij->...j',weights,pal**2.2)/np.maximum(total[...,None],1e-30))**(1/2.2)
 return np.concatenate([rgb,alpha[...,None]],axis=-1)

TABLE={t:field(np.linspace(0,11,N+1),t) for t in ('violet','blue')}

@njit(cache=True,inline='always')
def sm(x):
 x=min(1.,max(0.,x));return x*x*(3-2*x)

@njit(cache=True)
def lookup(r,lut):
 if r>=11:return (0.,0.,0.,0.)
 f=max(0.,r)*N/11.;i=int(f);u=f-i
 return (lut[i,0]+u*(lut[i+1,0]-lut[i,0]),lut[i,1]+u*(lut[i+1,1]-lut[i,1]),lut[i,2]+u*(lut[i+1,2]-lut[i,2]),lut[i,3]+u*(lut[i+1,3]-lut[i,3]))

@njit(cache=True)
def blend(a,b,w):
 if w<=0:return a
 if w>=1:return b
 aa=a[3]*(1-w);bb=b[3]*w;s=aa+bb
 if s<=1e-30:return (0.,0.,0.,0.)
 return ((a[0]*aa+b[0]*bb)/s,(a[1]*aa+b[1]*bb)/s,(a[2]*aa+b[2]*bb)/s,s)

@njit(cache=True)
def field_par(q,k,v):
 m=sm((q-.12)/.88);L=6.5+105.5*q;p=.5**(1/1.16);micro=11*(1+2*q);left=(1-m)*micro+m*L*p;right=(1-m)*micro+m*L*(1-p)
 e=1.8*sm((q-.45)/.55)*sm((v-.85)/.825);s=sm((v-.85)/.825)*sm((q-.35)/.57)
 old=left*(1+e);target=min(330.,v*165)/math.sqrt(1+(125*k)**2);support=old+(max(old,target)-old)*s
 return (m,p,left,right,e,s,support,9*q,9*q*(1+s),k)

@njit(cache=True)
def optical(x,y,p,lut):
 m,peak,left,right,e,s,support,B,B2,k=p;xm=x
 if e>0 and x<-left*.22:
  z=max(0.,-x/left-.22);xm=-left*(.22+2*z/(1+math.sqrt(1+4*(e/.78**2)*z)))
 t=xm/(left if xm<0 else right);u=max(0.,min(1.,peak+t*(peak if t<0 else 1-peak)))
 axial=(1-m)*11*abs(t)+m*11*t*t
 if axial>=11:return (0.,0.,0.,0.)
 yy=y-(B*math.tanh(.5*k*x*x/B) if B>0 else 0.)
 taper=max(0.,math.sin(math.pi*u**1.16))**1.06;asym=1+.018*math.sin(2*math.pi*u+.4)*math.sin(math.pi*u)
 scale=(1-m)+m*(3.9/3.25 if yy<0 else 7.2/3.25*asym)*taper
 return lookup(math.hypot(axial,yy/max(scale,1e-8)),lut)

@njit(cache=True)
def rgba(x,y,p,lut):
 old=optical(x,y,p,lut);m,peak,left,right,e,s,support,B,B2,k=p
 if s==0 or x>=-7:return old
 d=-x;u=d/support;w=s*sm((d-7)/19)
 if u>=1:return blend(old,(0.,0.,0.,0.),w)
 ax=11*u**2.35;yy=y-B2*math.tanh(.5*k*x*x/max(B2,1e-9));cross=(3.9/3.25 if yy<0 else 7.2/3.25)*max(0.,1-u)**.92
 return blend(old,lookup(math.hypot(ax,yy/max(cross,1e-9)),lut),w)

@njit(cache=True)
def project(x,y,line,coord,idx):
 # Same adjacent-segment projection as the approved reference.
 best=1e30;cx=0.;cy=0.
 for j in range(2):
  i=max(0,idx-1) if j==0 else min(len(line)-2,idx)
  dx=line[i+1,0]-line[i,0];dy=line[i+1,1]-line[i,1];d2=dx*dx+dy*dy
  xx=x-line[i,0];yy=y-line[i,1];f=min(1.,max(0.,(xx*dx+yy*dy)/max(d2,1e-16)));rx=xx-f*dx;ry=yy-f*dy;r2=rx*rx+ry*ry
  if r2>=best:continue
  best=r2;den=max(math.sqrt(d2),1e-12);u=coord[i]+f*(coord[i+1]-coord[i]);extra=-(rx*dx+ry*dy)/den
  if i==0 and f<1e-8:u+=max(0.,extra)
  elif i==len(line)-2 and f>1-1e-8:u+=min(0.,extra)
  cx=u;cy=(dy*rx-dx*ry)/den
 return cx,cy

@njit(cache=True)
def coeff(p,curved):
 m,peak,left,right,e,s,support,B,B2,k=p;table=np.empty((NX,9),np.float64)
 for i in range(NX):
  x=XMIN+i*STEP;xm=x
  if e>0 and x<-left*.22:
   z=max(0.,-x/left-.22);xm=-left*(.22+2*z/(1+math.sqrt(1+4*(e/.78**2)*z)))
  t=xm/(left if xm<0 else right);u=max(0.,min(1.,peak+t*(peak if t<0 else 1-peak)))
  taper=max(0.,math.sin(math.pi*u**1.16))**1.06;asym=1+.018*math.sin(2*math.pi*u+.4)*math.sin(math.pi*u)
  bend=B*math.tanh(.5*k*x*x/B) if B>0 else 0.;bend2=B2*math.tanh(.5*k*x*x/max(B2,1e-9))
  table[i,0]=(1-m)*11*abs(t)+m*11*t*t;table[i,1]=(1-m)+m*(3.9/3.25)*taper;table[i,2]=(1-m)+m*(7.2/3.25*asym)*taper;table[i,3]=bend-(bend2 if curved else 0.)
  z=max(0.,-x/support);table[i,4]=11*z**2.35;table[i,5]=(3.9/3.25)*max(0.,1-z)**.92;table[i,6]=(7.2/3.25)*max(0.,1-z)**.92;table[i,7]=0. if curved else bend2;table[i,8]=s*sm((-x-7)/19)
 return table

@njit(cache=True,inline='always')
def val(a,b,u):return a+(b-a)*u

@njit(cache=True,inline='always')
def cached(x,y,t,lut):
 if x<XMIN or x>=XMAX:return (0.,0.,0.,0.)
 z=(x-XMIN)/STEP;i=int(z);u=z-i;a=t[i];b=t[i+1];w=val(a[8],b[8],u);old=(0.,0.,0.,0.);new=old
 if w<1:
  ax=val(a[0],b[0],u)
  if ax<11:
   yy=y-val(a[3],b[3],u);j=1 if yy<0 else 2;sc=max(1e-8,val(a[j],b[j],u));r=math.sqrt(ax*ax+(yy/sc)**2);old=lookup(r,lut)
 if w>0:
  ax=val(a[4],b[4],u)
  if ax<11:
   yy=y-val(a[7],b[7],u);j=5 if yy<0 else 6;sc=max(1e-9,val(a[j],b[j],u));r=math.sqrt(ax*ax+(yy/sc)**2);new=lookup(r,lut)
 return blend(old,new,w)

coeff_cache=lru_cache(maxsize=96)(coeff)

@njit(cache=True,parallel=True)
def nearest_envelope(line,x0,y0,w,h,radius=32.):
 n=len(line);order=np.argsort(line[:,0]);out=np.full((h,w),-1,np.int32)
 for j in prange(h):
  y=y0+j+.5;hull=np.empty(n,np.int32);cross=np.empty(n,np.float64);count=0
  for ii in range(n):
   i=order[ii];px=line[i,0];dy=y-line[i,1]
   if abs(dy)>=radius:continue
   v=px*px+dy*dy;cut=-1e100
   while count>0:
    z=hull[count-1];zx=line[z,0];zd=y-line[z,1];u=zx*zx+zd*zd
    if px==zx:
     if v>u or (v==u and i>z):cut=1e100;break
     count-=1;continue
    cut=(v-u)/(2*(px-zx))
    if cut>cross[count-1]:break
    count-=1
   if cut==1e100:continue
   if count==0:cut=-1e100
   hull[count]=i;cross[count]=cut;count+=1
  if count==0:continue
  z=0
  for ix in range(w):
   x=x0+ix+.5
   while z+1<count and cross[z+1]<x:z+=1
   i=hull[z];dx=x-line[i,0];dy=y-line[i,1];d=dx*dx+dy*dy
   # Match original stable-index tie policy.
   if z+1<count and cross[z+1]==x:
    i2=hull[z+1];dx2=x-line[i2,0];dy2=y-line[i2,1];d2=dx2*dx2+dy2*dy2
    if d2<d or (d2==d and i2<i):i=i2;d=d2
   if d<radius*radius:out[j,ix]=i
 return out

def route(t):
 a=np.clip((np.asarray(t)-100)/1850,0,1);r=.11
 f=np.where(a<r,a*a/(2*r*(1-r)),np.where(a>1-r,1-(1-a)**2/(2*r*(1-r)),(a-r/2)/(1-r)))
 # Arc-length time, not angle time: keep speed through the continuous turn.
 dist=f*ARC[-1];x=np.interp(dist,ARC,PATH[:,0]);y=np.interp(dist,ARC,PATH[:,1]);z=np.clip((np.asarray(t)-2030)/210,0,1);b=np.sin(np.pi*z)**4
 return np.stack([x+3.5*b,y+2*b],axis=-1)

@njit(cache=True)
def pos(t,arc,path):
 a=min(1.,max(0.,(t-100)/1850));r=.11
 if a<r:f=a*a/(2*r*(1-r))
 elif a>1-r:f=1-(1-a)**2/(2*r*(1-r))
 else:f=(a-r/2)/(1-r)
 d=f*arc[-1];i=min(len(arc)-2,max(0,np.searchsorted(arc,d)-1));u=(d-arc[i])/(arc[i+1]-arc[i]);z=min(1.,max(0.,(t-2030)/210));b=math.sin(math.pi*z)**4
 return np.array([path[i,0]+u*(path[i+1,0]-path[i,0])+3.5*b,path[i,1]+u*(path[i+1,1]-path[i,1])+2*b])

@njit(cache=True)
def geometry_from_samples(p,v,a,pts):
 speed=math.sqrt(v[0]*v[0]+v[1]*v[1]);k=(v[0]*a[1]-v[1]*a[0])/speed**3 if speed>=.06 else 0.;k=max(-.045,min(.045,k));q0=sm((speed-.025)/1.65);qold=q0/math.sqrt(1+(k*(18+38*q0))**2);angle=math.atan2(v[1],v[0]) if speed>.015 else 0.;c=math.cos(angle);s=math.sin(angle)
 mix=sm((speed-.85)/.825);q=qold+(q0-qold)*mix
 empty=np.empty((0,2));empty1=np.empty(0)
 if mix<=0:return p,speed,k,qold,angle,empty,empty1,q,k,mix,0.,0.,0.
 ke=k*(1-mix);par=field_par(q,ke,speed);target=par[6]
 arc=np.zeros(len(pts));n=1;turn=0.;prev=angle+math.pi;last=pts[0]
 for i in range(1,len(pts)):
  dx=pts[i,0]-last[0];dy=pts[i,1]-last[1];d=math.hypot(dx,dy)
  if d<1e-7:break
  ang=math.atan2(dy,dx);delta=abs(math.atan2(math.sin(ang-prev),math.cos(ang-prev)));prev=ang
  if turn+delta>=2.35:
   frac=min(1.,max(0.,(2.35-turn)/max(delta,1e-12)));pts[i,0]=last[0]+frac*dx;pts[i,1]=last[1]+frac*dy;arc[i]=arc[i-1]+frac*d;n=i+1;break
  arc[i]=arc[i-1]+d;turn+=delta;last=pts[i];n=i+1
 avail=arc[n-1]
 if avail<2:return p,speed,k,qold,angle,empty,empty1,q,ke,mix,target,0.,avail
 cap=min(target,avail);count=int(math.ceil(cap/2))+1;line=np.empty((32+count,2));coord=np.empty(32+count);B=max(1e-9,9*q*(1+par[5]));idx=0
 for i in range(32):
  d=64-2*i;b=B*math.tanh(.5*ke*d*d/B);line[i,0]=p[0]+c*d-s*b;line[i,1]=p[1]+s*d+c*b;coord[i]=d
 for i in range(count):
  d=min(cap,2.*i);j=i+32
  while idx<n-2 and arc[idx+1]<d:idx+=1
  f=(d-arc[idx])/max(arc[idx+1]-arc[idx],1e-20);hx=pts[idx,0]+f*(pts[idx+1,0]-pts[idx,0]);hy=pts[idx,1]+f*(pts[idx+1,1]-pts[idx,1]);b=B*math.tanh(.5*ke*d*d/B);w=mix*sm(d/12);bx=p[0]-c*d-s*b;by=p[1]-s*d+c*b
  line[j,0]=bx*(1-w)+hx*w;line[j,1]=by*(1-w)+hy*w
  coord[j]=-(d+(target-cap)*sm((d-7)/max(cap-7,1e-9)) if cap>7 else d*target/cap)
 return p,speed,k,qold,angle,line,coord,q,ke,mix,target,cap,avail

@njit(cache=True)
def synthetic_geometry(t,arc,path):
 p=pos(t,arc,path);p1=pos(t-.5,arc,path);p2=pos(t-1,arc,path);v=(p-p1)/.5;a=(p-2*p1+p2)/.25
 pts=np.empty((222,2));pts[0]=p;tt=math.floor(t-1e-6);n=1
 while tt>t-220.001:
  pts[n]=pos(tt,arc,path);n+=1;tt-=1
 return geometry_from_samples(p,v,a,pts[:n])

def geometry_base(t):
 p,v,k,q,ang,line,coord,nq,ke,mix,target,cap,avail=synthetic_geometry(t,ARC,PATH)
 return p,v,k,q,ang,(line,coord,nq,ke,mix,target,cap,avail) if len(line) else None

def quintic(v):
 v=np.clip(v,0,1);return v*v*v*(10+v*(-15+6*v))

def strength(q,v):return float(sm((v-.85)/.825)*sm((q-.35)/.57))

def revised(t):
 p,v,k,q,angle,g=geometry_base(t)
 if g is None:return p,v,k,q,angle,g
 line,coord,nq,ke,mix,target,cap,avail=g
 c,s=math.cos(angle),math.sin(angle)
 times=np.r_[t,np.arange(math.floor(t-1e-6),t-220.001,-1.)]
 pts=route(times);arc=np.r_[0,np.cumsum(np.linalg.norm(np.diff(pts,axis=0),axis=1))]
 keep=np.r_[True,np.diff(arc)>1e-9];arc=arc[keep];pts=pts[keep]
 dist=np.minimum(cap,2*np.arange(len(line)-32,dtype=float))
 hist=np.column_stack([np.interp(dist,arc,pts[:,j]) for j in range(2)])
 bmax=max(1e-9,9*nq*(1+strength(nq,v)))
 bend=bmax*np.tanh(.5*ke*dist*dist/bmax)
 base=p+np.column_stack([-c*dist-s*bend,-s*dist+c*bend])
 w=float(quintic(mix));rear=base*(1-w)+hist*w
 fore=np.arange(64,0,-2,dtype=float)
 extra=6*np.tanh(.5*k*fore*fore/6)*np.exp(-(fore/32)**2)*w
 front=line[:32]+np.column_stack([-s*extra,c*extra])
 new=np.vstack([front,rear]);new[32]=p
 return p,v,k,q,angle,(new,coord,nq,ke,mix,target,cap,avail)

@njit(cache=True,inline='always')
def composite(z,ch,bg):
 a=int(min(255.,max(0.,round(z[3]*255))));v=int(min(255.,max(0.,round(z[ch]*255))))
 return (a*v+(255-a)*int(bg)+127)//255

@njit(cache=True,parallel=True)
def shade_rgb(x0,y0,ww,hh,px,py,c,s,oldtable,newtable,line,coord,idx,w,lut,bg):
 out=np.empty((H,W,3),np.uint8)
 for j in prange(H):
  for i in range(W):
   out[j,i,0]=bg[0];out[j,i,1]=bg[1];out[j,i,2]=bg[2]
  if j<y0 or j>=y0+hh:continue
  y=j+.5;Y=y-py;jj=j-y0
  for i in range(ww):
   n=idx[jj,i]
   if w==1 and n<0:continue
   x=x0+i+.5;X=x-px;a=(0.,0.,0.,0.);b=a
   if w<1:a=cached(c*X+s*Y,-s*X+c*Y,oldtable,lut)
   if n>=0:
    u,v=project(x,y,line,coord,n);b=cached(u,v,newtable,lut)
   z=blend(a,b,w)
   if z[3]>0:
    for ch in range(3):out[j,x0+i,ch]=composite(z,ch,bg[ch])
 return out

@njit(cache=True)
def shade_local_rgb(x0,y0,ww,hh,px,py,c,s,p,lut,bg):
 out=np.empty((H,W,3),np.uint8)
 for j in range(H):
  for i in range(W):
   out[j,i,0]=bg[0];out[j,i,1]=bg[1];out[j,i,2]=bg[2]
 for j in range(hh):
  y=y0+j+.5;Y=y-py
  for i in range(ww):
   X=x0+i+.5-px;z=rgba(c*X+s*Y,-s*X+c*Y,p,lut)
   if z[3]>0:
    for ch in range(3):out[y0+j,x0+i,ch]=composite(z,ch,bg[ch])
 return out

def render(t,theme='violet',radius=24.,new=True):
 p,v,k,q,angle,g=(revised(t) if new else geometry_base(t));c,s=math.cos(angle),math.sin(angle);oldp=field_par(q,k,v);rear=oldp[6]+30
 # Use the same conservative ROI as earlier reference (no removed material).
 box=np.array([[p[0]+a*c-b*s,p[1]+a*s+b*c] for a in [-rear,65] for b in [-35,35]])
 if g is not None:box=np.vstack([box,g[0]-30,g[0]+30])
 x0,y0=np.maximum(0,np.floor(box.min(0)).astype(int));x1,y1=np.minimum([W,H],np.ceil(box.max(0)).astype(int));ww=x1-x0;hh=y1-y0
 if g is None:
  a=shade_local_rgb(x0,y0,ww,hh,p[0],p[1],c,s,oldp,TABLE[theme],BG)
 else:
  line,coord,nq,ke,mix,target,cap,avail=g;w=float(sm(mix/.12));idx=nearest_envelope(line,int(x0),int(y0),int(ww),int(hh),radius);oldtable=coeff_cache(oldp,False) if w<1 else np.empty((1,9));newtable=coeff_cache(field_par(nq,ke,v),True)
  a=shade_rgb(x0,y0,ww,hh,p[0],p[1],c,s,oldtable,newtable,line,coord,idx,w,TABLE[theme],BG)
 return Image.fromarray(a,'RGB')

def main():
 ap=argparse.ArgumentParser();ap.add_argument('--theme',choices=['violet','blue'],default='violet');ap.add_argument('--fps',type=int,default=60);ap.add_argument('--time-ms',type=float);ap.add_argument('--output',type=Path,required=True);args=ap.parse_args()
 if not 1<=args.fps<=240:ap.error('fps must be between 1 and 240')
 set_num_threads(min(4,__import__('numba').config.NUMBA_NUM_THREADS))
 if args.time_ms is not None:render(args.time_ms,args.theme).save(args.output);return
 proc=subprocess.Popen(['ffmpeg','-y','-loglevel','error','-f','rawvideo','-pix_fmt','rgb24','-video_size',f'{W}x{H}','-framerate',str(args.fps),'-i','-','-an','-c:v','libx264','-preset','fast','-crf','12','-pix_fmt','yuv420p','-movflags','+faststart',str(args.output)],stdin=subprocess.PIPE)
 for t in np.arange(0,END,1000/args.fps):proc.stdin.write(render(t,args.theme).tobytes())
 proc.stdin.close()
 if proc.wait():raise RuntimeError('ffmpeg failed')
if __name__=='__main__':main()
