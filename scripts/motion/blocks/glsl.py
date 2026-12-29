"""블록 장면의 셰이더: 표면(SURFACE) → 빛(LIGHT, 그 뒤 고르기 SMOOTH) → 마무리(FINISH, 겉감의 결) → 흐림(DEEP, SHOW).

빛은 화면 점마다 광선을 쏘아 잰다: 햇빛이 닿는지, 하늘이 얼마나 보이는지, 옆 물건의 색이 얼마나 되튀는지. 이웃한 16점(4×4)이 한 벌의 고른 방향을
나눠 쏘고 고르기가 그 16점을 합쳐, 무작위 점이 없고 프레임마다 똑같다(지글거리지 않는다). 빛은 절반 크기로 재도 되고, 윤곽과 무늬는 마무리에서
제 크기로 여러 번 쏘아 매끈하게 한다.
"""

VERTEX = """#version 330
in vec2 v; void main(){ gl_Position=vec4(v,0.,1.); }"""

TRACE = """#version 330
uniform sampler2D prims,nodes; uniform int count;
uniform vec3 eye,right,up,ahead; uniform vec2 size,lens; uniform float focal;
uniform vec3 sun,sun_color,sky_high,sky_low; uniform float sun_wide;
struct Hit{ float t; int id; vec3 p; };
vec4 row(int k,int id){ return texelFetch(prims,ivec2(k,id),0); }
// 둥근 상자: 광선을 따라 잰 거리는 아래로 볼록해서 뉴턴 방법이 지나치지 않고 몇 번에 닿는다
float box(vec3 o,vec3 d,vec3 h,float r){
  vec3 m=1./d,k=abs(m)*h,a=-m*o-k,b=-m*o+k; float t=max(max(a.x,a.y),a.z),e=min(min(b.x,b.y),b.z); if(t>e||e<0.) return -1.;
  t=max(t,0.); vec3 c=h-r;
  for(int i=0;i<9;i++){ vec3 p=o+d*t,q=abs(p)-c,w=max(q,0.); float l=length(w); if(l<1e-6) return t>1e-5?t:-1.; float f=l-r,g=dot(w*sign(p),d)/l;
    if(f<2e-5) return (g<0.&&t>1e-5)?t:-1.; if(g>=-1e-5) return -1.; t-=f/g; if(t>e) return -1.; }
  return t; }
float ball(vec3 o,vec3 d,vec3 h){ o/=h; d/=h; float a=dot(d,d),b=dot(o,d),c=dot(o,o)-1.,s=b*b-a*c; return s<0.||c<0.?-1.:(-b-sqrt(s))/a; }
// 기둥(wall=0)과 그릇(wall>0). x: 모서리, y·z: 아래·위 반지름, w: 벽 두께
float tube(vec3 o,vec3 d,float h,vec4 s){
  float a=(s.y+s.z)*.5,k=(s.z-s.y)/(2.*h),best=1e9; bool open=s.w>0.;
  float A=dot(d.xz,d.xz)-k*k*d.y*d.y;
  for(int i=0;i<(open?2:1);i++){ float q=a-(i==1?s.w:0.)+k*o.y,B=dot(o.xz,d.xz)-k*d.y*q,C=dot(o.xz,o.xz)-q*q,D=B*B-A*C; if(D<0.||abs(A)<1e-9) continue;
    float t=(-B+(i==1?1.:-1.)*sqrt(D))/A,y=o.y+d.y*t; if(A<0.) { t=(-B+(i==1?-1.:1.)*sqrt(D))/A; y=o.y+d.y*t; }
    if(t>1e-5&&t<best&&y<h&&y>(i==1?s.w-h:-h)&&q+k*d.y*t>0.) best=t; }
  if(d.y!=0.){ float t=(-h-o.y)/d.y; vec2 p=o.xz+d.xz*t; if(d.y>0.&&t>1e-5&&t<best&&dot(p,p)<s.y*s.y) best=t;
    t=(h-o.y)/d.y; p=o.xz+d.xz*t; float l=length(p); if(d.y<0.&&t>1e-5&&t<best&&l<s.z&&(!open||l>s.z-s.w)) best=t;
    if(open){ t=(s.w-h-o.y)/d.y; p=o.xz+d.xz*t; if(d.y<0.&&t>1e-5&&t<best&&length(p)<a-s.w+k*(s.w-h)) best=t; } }
  return best<1e8?best:-1.; }
float meet(int id,vec3 ro,vec3 rd,bool ghosts,out vec3 at){
  vec4 a=row(0,id),b=row(1,id),c=row(2,id),e=row(3,id); int kind=int(e.w+.5); if((kind&8)!=0&&!ghosts) return -1.; kind&=7;
  vec3 q=ro-e.xyz,o=vec3(dot(q,a.xyz),dot(q,b.xyz),dot(q,c.xyz)),d=vec3(dot(rd,a.xyz),dot(rd,b.xyz),dot(rd,c.xyz)),h=vec3(a.w,b.w,c.w);
  d+=vec3(equal(d,vec3(0.)))*1e-7; vec4 s=row(5,id);
  float t=kind==0?box(o,d,h,s.x):kind==1?ball(o,d,h):tube(o,d,h.y,s); at=o+d*t; return t; }
bool trace(vec3 ro,vec3 rd,float far,bool any,bool ghosts,out Hit hit){
  hit.t=far; hit.id=-1; hit.p=vec3(0.); vec3 inv=1./(rd+vec3(equal(rd,vec3(0.)))*1e-7); int i=0;
  while(i<count){ vec4 a=texelFetch(nodes,ivec2(0,i),0),b=texelFetch(nodes,ivec2(1,i),0); vec3 p=(a.xyz-ro)*inv,q=(b.xyz-ro)*inv,l=min(p,q),h=max(p,q);
    float n=max(max(l.x,l.y),max(l.z,0.)),f=min(min(h.x,h.y),h.z);
    if(n>f||n>=hit.t){ i=int(a.w); continue; }
    if(b.w<0.){ i++; continue; }
    int leaf=int(b.w),first=leaf/8,end=first+leaf%8;
    for(int k=first;k<end;k++){ vec3 at; float t=meet(k,ro,rd,ghosts,at); if(t>0.&&t<hit.t){ hit.t=t; hit.id=k; hit.p=at; if(any) return true; } }
    i=int(a.w); }
  return hit.id>=0; }
vec3 normal(Hit hit){ int id=hit.id; vec4 a=row(0,id),b=row(1,id),c=row(2,id),s=row(5,id); vec3 p=hit.p,h=vec3(a.w,b.w,c.w),n; int kind=int(row(3,id).w+.5)&7;
  if(kind==0){ vec3 w=max(abs(p)-(h-s.x),0.); n=length(w)<1e-6?step(vec3(max(max(abs(p).x/h.x,abs(p).y/h.y),abs(p).z/h.z)),abs(p)/h)*sign(p):w*sign(p); }
  else if(kind==1) n=p/(h*h);
  else { float k=(s.z-s.y)/(2.*h.y),R=(s.y+s.z)*.5+k*p.y,l=max(length(p.xz),1e-6); vec3 side=vec3(p.x/l,-k,p.z/l); bool inner=s.w>0.&&l<R-s.w*.5&&p.y>s.w-h.y-1e-4;
    if(inner){ n=p.y<s.w-h.y+1e-3?vec3(0.,1.,0.):-side; n=normalize(mix(n,vec3(0.,1.,0.),smoothstep(h.y-s.x,h.y,p.y)*.8)); }
    else { float e=max(s.x,1e-5),v=max(abs(p.y)-(h.y-e),0.)/e,u=clamp((l-(R-e))/e,0.,1.); bool flat_=abs(p.y)>h.y-1e-4; n=normalize(side*(flat_?u*u*.9:1.)+vec3(0.,sign(p.y),0.)*(flat_?1.:v*v*.9)); } }
  return normalize(a.xyz*n.x+b.xyz*n.y+c.xyz*n.z); }
// 이어 붙인 조각의 이음새를 살처럼 부드럽게: 같은 겉감의 이웃 조각이 가까우면 그 면의 방향을 섞는다. near_far: 빛깔도 섞을지(무늬의 경계가 털처럼 번진다)
bool melts(int mat){ return mat==3||mat>=11&&mat<=14||mat==18||mat==19; }
vec3 melt(Hit hit,vec3 w,vec3 n,float ruffle,inout vec3 colour_){
  int mat=int(row(4,hit.id).w+.5); if(!melts(mat)) return n; vec4 mine=row(5,hit.id); vec3 sum=n,tint=colour_; float all=1.,own=min(row(0,hit.id).w,min(row(1,hit.id).w,row(2,hit.id).w)); int i=0;
  while(i<count){ vec4 a=texelFetch(nodes,ivec2(0,i),0),b=texelFetch(nodes,ivec2(1,i),0); if(any(lessThan(w,a.xyz-.05))||any(greaterThan(w,b.xyz+.05))){ i=int(a.w); continue; }
    if(b.w<0.){ i++; continue; }
    int leaf=int(b.w),first=leaf/8,end=first+leaf%8;
    for(int k=first;k<end;k++){ vec4 e=row(3,k); int kind=int(e.w+.5)&7; if(k==hit.id||kind>1||int(row(4,k).w+.5)!=mat) continue;
      vec4 x=row(0,k),y=row(1,k),z=row(2,k); vec3 q=w-e.xyz,p=vec3(dot(q,x.xyz),dot(q,y.xyz),dot(q,z.xyz)),h=vec3(x.w,y.w,z.w),m; float d,wide=min(.05,.55*min(own,min(h.x,min(h.y,h.z))));
      if(kind==1){ float u=length(p/h),v=length(p/(h*h)); d=u*(u-1.)/max(v,1e-6); m=p/(h*h); }
      else { float r=row(5,k).x; vec3 c=abs(p)-(h-r); d=length(max(c,0.))+min(max(c.x,max(c.y,c.z)),0.)-r; m=max(c,1e-5)*sign(p); }
      float s=.5*(1.-smoothstep(0.,wide,abs(d))); if(s>0.){ s/=1.-s; sum+=s*normalize(x.xyz*m.x+y.xyz*m.y+z.xyz*m.z); }
      float t=.5*(1.-smoothstep(0.,min(wide*.6,.016),abs(d)+ruffle)); if(t>0.){ t/=1.-t; tint+=t*row(4,k).rgb; all+=t; } }
    i=int(a.w); }
  colour_=tint/all; return normalize(sum); }
vec3 sky(vec3 d){ return mix(sky_low,sky_high,clamp(d.y*.8+.35,0.,1.)); }
vec3 ray(vec2 pixel,vec2 full){ vec2 u=(2.*pixel-full)/full.y-lens; return normalize(u.x*right+u.y*up+focal*ahead); }
"""

SURFACE = TRACE + """
out vec4 o;
void main(){ vec3 d=ray(gl_FragCoord.xy,size); Hit h; o=vec4(0.,0.,0.,-1.); if(trace(eye,d,1e4,false,true,h)){ vec3 c=vec3(0.); o=vec4(melt(h,eye+d*h.t,normal(h),0.,c),h.t); } }"""

LIGHT = TRACE + """
uniform sampler2D surface; uniform int first,last,total; out vec4 o;
vec3 cosine(vec3 n,vec2 u){ float a=6.2831853*u.x,r=sqrt(u.y); vec3 t=normalize(abs(n.y)<.9?cross(n,vec3(0.,1.,0.)):cross(n,vec3(1.,0.,0.))),b=cross(n,t); return normalize(t*cos(a)*r+b*sin(a)*r+n*sqrt(max(1.-u.y,1e-4))); }
vec3 toward(vec2 u){ float a=6.2831853*u.x,r=sqrt(u.y)*sun_wide; vec3 t=normalize(cross(sun,vec3(0.,0.,1.))),b=cross(sun,t); return normalize(sun+(t*cos(a)+b*sin(a))*r); }
vec2 even(float k,vec2 off){ return fract(off+k*vec2(.7548776662466927,.5698402909980532)); }
void main(){ vec4 g=texelFetch(surface,ivec2(gl_FragCoord.xy),0); o=vec4(0.); if(g.w<0.) return;
  ivec2 c=ivec2(gl_FragCoord.xy)&3; int turn=((c.x^c.y)&1)*8+(c.y&1)*4+(((c.x^c.y)>>1)&1)*2+((c.y>>1)&1);  // 4×4 안의 차례(바이어 무늬)
  vec3 n=g.xyz,p=eye+ray(gl_FragCoord.xy,size)*g.w; p+=n*(1e-3+4e-4*g.w); Hit h;
  for(int s=first;s<last;s++){ float k=float(s*16+turn); vec2 a=even(k,vec2(.5)),b=even(k,vec2(.13,.71));
    vec3 l=toward(a); float lit=dot(n,l)>0.&&!trace(p,l,1e3,true,false,h)?1.:0.; o.a+=lit;
    vec3 w=vec3(1.),d=cosine(n,b),q=p;
    for(int j=0;j<2;j++){ if(!trace(q,d,1e3,false,false,h)){ o.rgb+=w*sky(d); break; }
      if(j==0){ w*=mix(.22,1.,smoothstep(0.,.2,h.t)); o.a-=lit*.75*(1.-smoothstep(0.,.17,h.t)); }  // 발·그릇 밑처럼 바싹 붙은 곳의 그늘(해가 드는 쪽도)
      vec4 col=row(4,h.id); int mat=int(col.w+.5); if(mat==4){ o.rgb+=w*col.rgb*1.6; break; }
      vec3 m=normal(h); q=q+d*h.t+m*2e-3; w*=min(mix(col.rgb,vec3(dot(col.rgb,vec3(.3,.5,.2))),.45),vec3(.9));  // 되튀는 빛깔은 옅게(풀밭에서 털이 푸르게 물들지 않게)
      Hit z; float f=dot(m,sun);
      if(f>0.&&!trace(q,toward(even(k,vec2(.37+.2*float(j),.29))),1e3,true,false,z)) o.rgb+=w*sun_color*f;
      if(j==1){ o.rgb+=w*sky(m)*.45; break; }
      d=cosine(m,even(k,vec2(.83,.41))); } }
  o/=float(total); }"""

# 이웃의 빛과 섞어 고르기(à-trous). 같은 면의 점끼리만 섞는다. 그림자(a)는 가까운 점하고만
SMOOTH = """#version 330
uniform sampler2D light,surface; uniform int gap; uniform float shadow; uniform vec2 size,lens; uniform vec3 right,up,ahead; uniform float focal; out vec4 o;
vec3 at(ivec2 p,float t){ vec2 u=(2.*(vec2(p)+.5)-size)/size.y-lens; return normalize(u.x*right+u.y*up+focal*ahead)*t; }
void main(){ ivec2 p=ivec2(gl_FragCoord.xy),end=ivec2(size)-1; vec4 g=texelFetch(surface,p,0),c=texelFetch(light,p,0); if(g.w<0.){ o=c; return; }
  vec3 q=at(p,g.w); float K[3]=float[3](.375,.25,.0625),wide=g.w*2./(size.y*focal)*float(gap); vec4 sum=vec4(0.),all=vec4(0.);
  for(int y=-2;y<=2;y++) for(int x=-2;x<=2;x++){ ivec2 r=p+ivec2(x,y)*gap; if(any(lessThan(r,ivec2(0)))||any(greaterThan(r,end))) continue;
    vec4 e=texelFetch(surface,r,0); if(e.w<0.) continue; vec3 d=at(r,e.w)-q; float w=K[abs(x)]*K[abs(y)]*pow(max(dot(e.xyz,g.xyz),0.),24.)*exp(-pow(abs(dot(d,g.xyz))/(wide*.6+1e-3),2.)-pow(length(d)/(wide*9.+1e-3),2.));
    vec4 v=texelFetch(light,r,0),m=vec4(w,w,w,x==0&&y==0?w:w*shadow); sum+=v*m; all+=m; }
  o=sum/max(all,vec4(1e-6)); }"""

FINISH = TRACE + """
uniform sampler2D surface,light; uniform vec2 rough_size; uniform int first,last,total; uniform vec3 back_high,back_low,haze; uniform float haze_far,exposure;
uniform vec4 puffs[64]; uniform vec4 puffs_ink[64]; uniform int puffs_count;
uniform vec4 beam; uniform float focus,soft_far,soft_most;  // beam: 창으로 든 햇빛이 닿는 바닥(x,y,z)과 세기. focus보다 먼 곳은 흐려진다(반지름은 점 수)
layout(location=0) out vec4 o; layout(location=1) out vec4 front; bool near_; float blur_;  // o: 빛깔과 흐릴 만큼, front: 화면 앞에 걸치는 것만 따로
float hash(vec2 p){ vec3 a=fract(vec3(p.xyx)*.1031); a+=dot(a,a.yzx+33.33); return fract((a.x+a.y)*a.z); }
float noise(vec2 p){ vec2 i=floor(p),f=fract(p); f=f*f*(3.-2.*f); return mix(mix(hash(i),hash(i+vec2(1.,0.)),f.x),mix(hash(i+vec2(0.,1.)),hash(i+1.),f.x),f.y); }
float hash3(vec3 p){ p=fract(p*.1031); p+=dot(p,p.zyx+31.32); return fract((p.x+p.y)*p.z); }
float noise3(vec3 p){ vec3 i=floor(p),f=fract(p); f=f*f*(3.-2.*f); vec2 e=vec2(0.,1.);
  return mix(mix(mix(hash3(i),hash3(i+e.yxx),f.x),mix(hash3(i+e.xyx),hash3(i+e.yyx),f.x),f.y),mix(mix(hash3(i+e.xxy),hash3(i+e.yxy),f.x),mix(hash3(i+e.xyy),hash3(i+1.),f.x),f.y),f.z); }
float seen(float period,float foot){ return 1.-smoothstep(.22,.6,foot/period); }  // 무늬 한 칸이 화면의 점보다 잘면 옅어진다(지글거리지 않게)
// 물결: 여러 쪽으로 흐르는 물마루를 겹친 면의 방향. h는 물마루의 높이(-1~1)
vec3 ripple(vec2 w,float time,float amp,float foot,out float h){ vec2 g=vec2(0.); h=0.; float k=3.1,a=.055,z=1.; for(int i=0;i<6;i++){ float t=float(i)*2.1+.4; vec2 d=vec2(cos(t),sin(t)); float x=dot(d,w)*k+time*(.9+.55*float(i))+h*.6;
    a*=mix(1.,seen(6.2831853/k,foot),.9); g+=d*cos(x)*a*k; h+=sin(x)*z; z*=.62; k*=1.62; a*=.56; } h/=2.4; return normalize(vec3(-g.x*amp,1.,-g.y*amp)); }
float strands(vec3 q){ return noise3(q)*.65+noise3(q*2.1+7.)*.35; }
// 뜨개 한 코의 높이: 두 가닥이 V자로 만난다
float stitch(vec2 q){ q/=vec2(.021,.017); float x=fract(q.x)*2.-1.,y=q.y-abs(x)*.75,b=1.-abs(abs(x)-.5)*2.; return sqrt(max(b,0.))*(.55+.45*cos(6.2831853*y)); }
float weave(vec2 q){ q/=.0075; vec2 a=abs(fract(q)-.5)*2.; float over=mod(floor(q.x)+floor(q.y),2.); return mix(sqrt(max(1.-a.x*a.x,0.)),sqrt(max(1.-a.y*a.y,0.)),over)*.8+.2*mix(1.-a.y,1.-a.x,over); }
float wood(vec3 q){ float bend=noise(vec2(q.y*2.2,q.x*9.))*.05; return .5+.5*sin((q.x+bend)*150.+noise(q.xy*vec2(40.,3.))*5.); }
// 라면 면발의 높이: 구불구불한 가닥이 나란히 눕는다. s가 다르면 다른 켜
float noodle(vec2 q,float s){ vec2 w=q+.016*(vec2(noise(q*31.+s),noise(q*31.+s+17.))-.5); float u=abs(fract((w.y+.0062*sin(w.x*118.+s))/.0145)-.5)*2.; return sqrt(max(1.-u*u,0.)); }
float noodles(vec2 q){ float k=noise(q*13.+3.); return max(noodle(q,0.)*(.72+.5*k),noodle(mat2(.42,.91,-.91,.42)*q,5.)*(1.22-.5*k)); }
// 겉감: 빛깔을 바꾸고 면을 잘게 흔든다. p·m: 조각 안에서의 자리와 방향, foot: 화면의 한 점이 덮는 크기(m)
vec3 skin(vec3 c,int mat,vec3 w,vec3 p,vec3 h,vec3 m,mat3 axes,float foot,inout vec3 n){
  vec3 long_=h.x>=h.y&&h.x>=h.z?vec3(1.,0.,0.):h.y>=h.z?vec3(0.,1.,0.):vec3(0.,0.,1.),a=abs(m); vec2 flat_=a.x>a.y&&a.x>a.z?p.zy:a.y>a.z?p.xz:p.xy;
  if(mat==1){ vec2 q=w.xz; float width=.3,i=floor(q.x/width),b=(q.y+i*1.37)/2.4,u=fract(q.x/width),v=fract(b); vec2 e=vec2(min(u,1.-u)*width,min(v,1.-v)*2.4); float s=seen(.02,foot);
    float ring=noise(vec2(q.x*7.+i*5.,q.y*.9+i*9.)),line=.5+.5*sin((q.x+ring*.12)*210.+noise(vec2(q.x*30.,q.y*1.5))*4.);
    c*=(.9+.16*hash(vec2(i,floor(b))))*mix(.62,1.,smoothstep(.0015,.007,min(e.x,e.y)))*(.95+.08*ring+.07*(noise(vec2(q.x*46.,q.y*2.6+i*9.))-.5))*mix(1.,.94+.1*line,s); }
  else if(mat==3){ float s=seen(.012,foot),z=seen(.03,foot); vec3 k=vec3(210.)-long_*145.,q=(p+.014*(noise3(p*24.)-.5))*k; float e=.35,f=strands(q),big=noise3(p*17.);
    vec3 d=vec3(strands(q+vec3(e,0.,0.)),strands(q+vec3(0.,e,0.)),strands(q+vec3(0.,0.,e)))-f; c*=mix(1.,.86+.28*f,s)*mix(1.,.94+.12*big,z); n=normalize(n-axes*(d-m*dot(d,m))*(1.05*s)); }
  else if(mat==5){ float s=seen(.05,foot); vec2 q=mat2(.8,.6,-.6,.8)*w.xz,r=mat2(.28,.96,-.96,.28)*w.xz; float blade=noise(q*vec2(150.,34.))*.5+noise(r*vec2(170.,40.)+9.)*.5; c*=mix(1.,.62+.76*blade,s)*(.84+.18*noise(q*1.7)+.14*noise(r*7.)); }
  else if(mat==6){ vec2 q=fract(w.xz/.55),e=min(q,1.-q)*.55; vec2 i=floor(w.xz/.55); c*=(mod(i.x+i.y,2.)<.5?1.:.9)*(.97+.06*hash(i))*mix(.78,1.,smoothstep(.003,.01,min(e.x,e.y)))*(.98+.04*noise(w.xz*24.)); }
  else if(mat==7) c*=(.9+.12*noise(w.xz*3.))*mix(1.,.86+.26*noise(w.xz*150.),seen(.014,foot));
  else if(mat==8||mat==13){ float s=seen(.0075,foot)*(mat==8?1.:.8),e=.0011,f=weave(flat_); vec2 d=vec2(weave(flat_+vec2(e,0.)),weave(flat_+vec2(0.,e)))-f; c*=mix(1.,.84+.22*f+.16*(noise3(p*vec3(210.,30.,210.))-.5),s)*(.94+.12*noise3(p*23.));
    vec3 g=a.x>a.y&&a.x>a.z?vec3(0.,d.y,d.x):a.y>a.z?vec3(d.x,0.,d.y):vec3(d,0.); n=normalize(n-axes*g*(.42*s)); }
  else if(mat==9){ float s=seen(.016,foot),f=noise3(p*vec3(120.,40.,120.)),e=.4; vec2 d=vec2(noise3(p*vec3(120.,40.,120.)+vec3(e,0.,0.)),noise3(p*vec3(120.,40.,120.)+vec3(0.,0.,e)))-f; float row_=.5+.5*cos(length(p.xz)*260.);
    c*=mix(1.,(.74+.42*f)*(.93+.1*row_),s)*(.95+.1*noise(p.xz*9.)); n=normalize(n-axes*vec3(d.x,0.,d.y)*(1.2*s)); }
  else if(mat==10){ vec3 q=long_.x>.5?vec3(p.z+p.y*.6,p.x,0.):long_.y>.5?vec3(p.x+p.z*.7,p.y,0.):vec3(p.x+p.y*.6,p.z,0.); c*=mix(1.,.9+.15*wood(q),seen(.03,foot))*(.95+.1*noise(q.xy*vec2(14.,2.))); }
  else if(mat==12){ float s=seen(.02,foot),e=.002; vec2 q=vec2(a.x>a.z?p.z:p.x,p.y); float f=stitch(q); vec2 d=vec2(stitch(q+vec2(e,0.)),stitch(q+vec2(0.,e)))-f; s*=1.-smoothstep(.75,.95,a.y); c*=mix(1.,.76+.34*f,s);
    n=normalize(n-axes*(a.x>a.z?vec3(0.,d.y,d.x):vec3(d.x,d.y,0.))*(.8*s)); }
  else if(mat==14){ vec3 q=p*vec3(170.,9.,170.); float s=seen(.012,foot),f=noise3(q),e=.4; vec3 d=vec3(noise3(q+vec3(e,0.,0.)),f,noise3(q+vec3(0.,0.,e)))-f; c*=mix(1.,.76+.46*f,s); n=normalize(n-axes*(d-m*dot(d,m))*(.8*s)); }
  else if(mat==17){ float s=seen(.012,foot),e=.4,f=noise3(p*130.); vec3 d=vec3(noise3(p*130.+vec3(e,0.,0.)),noise3(p*130.+vec3(0.,e,0.)),noise3(p*130.+vec3(0.,0.,e)))-f; c*=mix(1.,.7+.55*f,s); n=normalize(n-axes*(d-m*dot(d,m))*(1.1*s)); }
  else if(mat==16) c*=.92+.16*noise3(p*26.);
  else if(mat==20){ vec2 q=flat_/vec2(.3,.3),i=floor(q),e=min(fract(q),1.-fract(q))*.3; c*=(.96+.07*hash(i))*mix(1.,mix(.74,1.,smoothstep(.003,.009,min(e.x,e.y))),seen(.05,foot)); }
  else if(mat==21){ vec2 q=flat_/vec2(.3,.105); float r=floor(q.y); q.x+=mod(r,2.)*.5; vec2 e=min(fract(q),1.-fract(q))*vec2(.3,.105); float in_=smoothstep(.003,.01,min(e.x,e.y)); c=mix(c,mix(c*1.25+.05,c*(.82+.34*hash(vec2(floor(q.x),r)))*(.94+.12*noise(flat_*60.)),in_),seen(.08,foot)); }
  else if(mat==23){ float s=seen(.0145,foot),e=.0013,f=noodles(flat_); vec2 d=vec2(noodles(flat_+vec2(e,0.)),noodles(flat_+vec2(0.,e)))-f; c*=mix(.86,.42+.66*f,s);
    n=normalize(n-axes*(a.x>a.y&&a.x>a.z?vec3(0.,d.y,d.x):a.y>a.z?vec3(d.x,0.,d.y):vec3(d,0.))*(1.1*s)); }
  return c; }
vec4 lit(vec3 w,vec3 n){ // 절반 크기로 잰 빛에서 같은 면의 이웃을 찾아 읽는다
  vec3 d=w-eye; float z=dot(d,ahead); vec2 u=vec2(dot(d,right),dot(d,up))*focal/z+lens,q=(u*rough_size.y+rough_size)*.5-.5; ivec2 b=ivec2(floor(q)),end=ivec2(rough_size)-1; vec2 f=q-vec2(b);
  float wide=length(d)*2./(rough_size.y*focal); vec4 sum=vec4(0.); float all=0.;
  for(int pass_=0;pass_<2;pass_++){ int lo=pass_==0?0:-2,hi=pass_==0?1:3;
    for(int y=lo;y<=hi;y++) for(int x=lo;x<=hi;x++){ ivec2 r=clamp(b+ivec2(x,y),ivec2(0),end); vec4 e=texelFetch(surface,r,0); if(e.w<0.) continue;
      vec3 p=eye+ray(vec2(r)+.5,rough_size)*e.w; vec2 a=abs(vec2(x,y)-f); float k=pass_==0?(1.-a.x)*(1.-a.y):exp(-dot(a,a)*.5);
      k*=pow(max(dot(e.xyz,n),0.),10.)*exp(-pow(abs(dot(p-w,n))/(wide*1.2+1e-3),2.)); sum+=texelFetch(light,r,0)*k; all+=k; }
    if(all>.02) return sum/all; }
  return vec4(sky(n)*.4,.5); }
// 창틀 모양으로 드는 햇빛: 해 쪽에서 본 자리가 네 칸 안이면 1
float pane(vec3 w){ if(beam.w<=0.) return 0.; vec3 t=normalize(cross(vec3(0.,1.,0.),sun)),b=cross(sun,t),q=w-beam.xyz; vec2 u=vec2(dot(q,t),dot(q,b)),a=abs(u)-vec2(.62,.7); float soft_=.05;
  float in_=(1.-smoothstep(-soft_,soft_,a.x))*(1.-smoothstep(-soft_,soft_,a.y)),bar=smoothstep(.015,.065,abs(u.x))*smoothstep(.015,.065,abs(u.y)); return in_*bar*beam.w; }
// 매끈한 것에 비치는 둘레: 안 보이는 벽·천장까지 비치고, 큰 창 같은 밝은 네모가 하나 뜬다
vec3 mirror(vec3 w,vec3 n,vec3 d,float rough,int k){ vec2 u=fract(vec2(.5)+float(k)*vec2(.7548776662,.5698402909)); float a=6.2831853*u.x,l=sqrt(u.y)*rough; vec3 r=reflect(d,n); r=normalize(r+l*(cos(a)*right+sin(a)*up)); if(dot(r,n)<0.) r=reflect(r,n);
  Hit z; if(!trace(w+n*2e-3,r,1e3,false,true,z)) return sky(r)*1.1; vec4 c=row(4,z.id); if(int(c.w+.5)==4) return c.rgb; vec3 m=normal(z),q=w+r*z.t; Hit y; float f=max(dot(m,sun),0.);
  if(f>0.&&trace(q+m*2e-3,sun,1e3,true,false,y)) f=0.; bool wall=(int(row(3,z.id).w+.5)&8)!=0; float lamp=wall?smoothstep(.62,.72,dot(r,normalize(sun+vec3(0.,-.25,0.))))*2.2:0.; return c.rgb*(sky(m)*.55+sun_color*f*.8)+sun_color*lamp; }
vec3 film(vec3 c){ return (c*(2.51*c+.03))/(c*(2.43*c+.59)+.14); }
// 김(solid.VAPOR): 광선이 부딪히는 면이 아니라, 지나는 두께만큼 옅게 얹히는 덩이. far: 그 뒤의 것까지의 거리(가까운 것에는 가린다)
vec3 vapor(vec3 back,vec3 d,float far){ float clear_=1.; vec3 sum=vec3(0.),day=(sky_high+sky_low)*.62+sun_color*.5;
  for(int i=0;i<puffs_count;i++){ vec4 puff=puffs[i]; vec3 q=puff.xyz-eye; float s=dot(q,d); if(s<.05) continue; vec3 m=d*s-q; float x=dot(m,m)/(puff.w*puff.w); if(x>=1.) continue;
    float a=1.-x; a*=a*puffs_ink[i].a*smoothstep(-puff.w,puff.w*.5,far-s)*(.55+1.1*noise3((m/puff.w)*1.7+float(i)*3.7)); a=clamp(a*1.7,0.,.94); sum+=clear_*a*puffs_ink[i].rgb*day; clear_*=1.-a; }
  return back*clear_+sum; }
vec3 solid_(vec3 d,int k,out float far_){ Hit h; near_=false; blur_=soft_most; far_=1e4; if(!trace(eye,d,1e4,false,true,h)) return mix(back_low,back_high,smoothstep(-.02,.55,d.y));
  far_=h.t; float z=h.t*dot(d,ahead); blur_=min(soft_far*max(1.-focus/z,0.),soft_most); near_=row(3,h.id).w>15.5; vec4 c=row(4,h.id); int mat=int(c.w+.5); if(mat==4) return c.rgb;
  vec4 e0=row(0,h.id),e1=row(1,h.id),e2=row(2,h.id); mat3 axes=mat3(e0.xyz,e1.xyz,e2.xyz); vec3 n0=normal(h),w=eye+d*h.t,p=h.p,big=vec3(e0.w,e1.w,e2.w); float foot=z*2./(size.y*focal);
  vec3 tint=c.rgb,n1=melt(h,w,n0,mat==3?.008*noise3(p*90.):0.,tint),n=n1; tint=skin(tint,mat,w,p,big,transpose(axes)*n0,axes,foot,n); float crest=0.; vec4 s=row(5,h.id); if(mat==18&&s.z>0.&&n0.y>.5){ n=ripple(w.xz,s.y,s.z*2.2,foot,crest); tint*=1.+.13*crest*min(s.z*2.,1.); } vec4 l=lit(w,n1);
  float sharp=max(dot(n1,-d),0.),f=max(dot(n,sun),0.),edge=pow(max(1.-sharp,0.),3.),spec=max(dot(n,normalize(sun-d)),0.),beam_=beam.w>0.?.86+pane(w):1.; vec3 day=sun_color*l.a*beam_,out_=tint*(l.rgb+day*f);
  if(mat==2){ vec3 r=mirror(w,n,d,.1,k); out_=out_*.22+r*mix(tint,vec3(1.),.25+.5*edge)*.8+day*pow(spec,90.)*1.2; }
  else if(mat==15){ float g=.045+.6*pow(max(1.-sharp,0.),4.); out_=out_*(1.-g*.6)+mirror(w,n,d,.03,k)*g+day*pow(spec,160.)*1.3; }
  else if(mat==18){ float g=.07+.55*pow(max(1.-max(dot(n,-d),0.),0.),4.); out_=out_*(1.-g*.7)+mirror(w,n,d,.04,k)*g+day*pow(spec,120.)*1.1+l.rgb*smoothstep(.45,.9,crest)*.05; }
  else if(mat==19) out_=tint*(l.rgb*1.1+day*(.3+.45*f)+(l.rgb+day*.3)*edge*.25);  // 폭신한 연기: 번들거리지 않고 속까지 환하다
  else if(mat==1||mat==6){ float g=.035+.42*pow(max(1.-sharp,0.),4.); out_=out_*(1.-g*.5)+mirror(w,n1,d,.13,k)*g*.8+day*pow(spec,40.)*.12; }
  else if(mat==10) out_+=day*f*pow(spec,36.)*.22+l.rgb*edge*.08;
  else if(mat==3){ float rim=pow(max(1.-sharp,0.),2.2); out_+=(l.rgb*.42+day*.3*max(dot(n1,sun)*.5+.5,0.))*rim*mix(tint,vec3(1.),.35); }  // 털 가장자리에 도는 빛
  else if(mat==8||mat==9||mat==12||mat==13) out_+=(l.rgb*.3+day*f*.2)*edge*mix(tint,vec3(1.),.3);
  else if(mat==11) out_+=tint*vec3(.13,.035,.01)*(l.rgb+day*f*.6)+day*f*pow(spec,22.)*.07+l.rgb*edge*.07;
  else if(mat==14) out_+=day*f*pow(spec,18.)*.13+l.rgb*edge*.1;
  else if(mat==16){ out_+=tint*vec3(.9,1.,.4)*day*max(-dot(n,sun),0.)*.4+l.rgb*edge*.06; }
  else if(mat==0) out_+=day*f*pow(spec,48.)*.1+l.rgb*edge*.05;
  else if(mat==20) out_+=day*f*pow(spec,60.)*.3+l.rgb*edge*.2;
  else if(mat==21) out_+=l.rgb*edge*.04;
  else if(mat==23) out_+=day*f*pow(spec,40.)*.3+l.rgb*edge*.1;
  else if(mat==22){ vec3 m=abs(transpose(axes)*n0); if(m.y<.5){ vec2 g=m.x>m.z?p.zy:p.xy,cell=vec2(.95,1.05); g.y-=big.y-.2; vec2 i=floor(g/cell),e=abs(fract(g/cell)-.5)*cell; float b=foot+.01,in_=(1.-smoothstep(.27-b,.27+b,e.x))*(1.-smoothstep(.3-b,.3+b,e.y)),h_=hash(i+floor(row(3,h.id).xz*7.));
    out_=mix(out_,h_<s.y?mix(vec3(1.7,1.05,.42),vec3(1.35,1.3,1.05),hash(i+31.))*(.55+.6*hash(i+9.)):(l.rgb+day*.25)*vec3(.2,.29,.36),in_); } }
  return mix(out_,haze,1.-exp(-pow(h.t/haze_far,2.))); }
vec3 colour(vec3 d,int k){ float far_; vec3 c=solid_(d,k,far_); return puffs_count>0?vapor(c,d,far_):c; }
void main(){ o=vec4(0.); front=vec4(0.); for(int k=first;k<last;k++){ vec2 j=fract(vec2(.5)+float(k)*vec2(.7548776662,.5698402909));
    vec3 c=min(colour(ray(gl_FragCoord.xy-.5+j,size),k),vec3(6.))*exposure; float m=max(max(c.r,c.g),max(c.b,1e-4)); c=mix(film(c),c/m*film(vec3(m)),.72); c=clamp(c,0.,1.);  // 빛깔이 바래거나 노랗게 밀리지 않게 색조를 지켜 누른다
    if(near_) front+=vec4(c,1.); else o+=vec4(c,blur_); }
  o/=float(total); front/=float(total); }"""

# 뒤를 흐리게: 주인공보다 먼 점만 둘레의 먼 점들과 섞는다(또렷한 것의 빛깔이 번져 나오지 않는다). 앞에 걸친 것이 가린 자리는 둘레로 메운다
DEEP = """#version 330
uniform sampler2D light,front; uniform vec2 size; uniform float blur; out vec4 o;
void main(){ ivec2 p=ivec2(gl_FragCoord.xy),end=ivec2(size)-1; vec4 a=texelFetch(light,p,0); float open=1.-texelFetch(front,p,0).a; vec3 mine=a.rgb/max(open,.02); float far=a.a/max(open,.02),most=far; bool fill=blur>0.&&open<.9;
  for(int i=0;i<4;i++){ ivec2 q=clamp(p+ivec2(i<2?(i*4-2):0,i<2?0:(i*4-10)),ivec2(0),end); float u=1.-texelFetch(front,q,0).a; if(u>.5) most=max(most,texelFetch(light,q,0).a/u); }
  float r=fill?max(far,blur):far; if(r<.6){ o=vec4(mine,1.); return; }
  vec3 sum=mine*(fill?open:1.); float all=fill?open+1e-4:1.;
  for(int i=0;i<64;i++){ float l=sqrt((float(i)+.5)/64.)*r,w=float(i)*2.3999632; ivec2 q=p+ivec2(round(l*vec2(cos(w),sin(w)))); if(any(lessThan(q,ivec2(0)))||any(greaterThan(q,end))) continue;
    vec4 e=texelFetch(light,q,0); float u=1.-texelFetch(front,q,0).a; if(u<.05) continue; float k=u*(fill?1.:smoothstep(.5,.9,e.a/u/far)); sum+=e.rgb/u*k; all+=k; }
  o=vec4(mix(mine,sum/all,fill?1.:smoothstep(.7,.95,far/max(most,1e-3))*smoothstep(.6,1.4,r)),1.); }"""

SHOW = """#version 330
uniform sampler2D light,front; uniform vec2 size; uniform float blur; out vec4 o;
vec3 soft(ivec2 p){ // 화면 앞에 걸치는 것을 둥글게 번지게 해서 얹는다
  vec3 back=texelFetch(light,p,0).rgb; if(blur<=0.) return back; vec4 n=vec4(0.); ivec2 end=ivec2(size)-1;
  for(int i=0;i<64;i++){ float r=sqrt((float(i)+.5)/64.)*blur,w=float(i)*2.3999632; n+=texelFetch(front,clamp(p+ivec2(round(r*vec2(cos(w),sin(w)))),ivec2(0),end),0); }
  n/=64.; return n.rgb+(1.-n.a)*back; }
void main(){ ivec2 p=ivec2(gl_FragCoord.xy); vec2 v=gl_FragCoord.xy/size*2.-1.; vec3 c=soft(ivec2(p.x,int(size.y)-1-p.y));
  c=pow(c,vec3(1./2.2))*(1.-.1*clamp(v.x*v.x*.6+v.y*v.y*.7-.35,0.,1.)); float d=fract(52.9829189*fract(dot(gl_FragCoord.xy,vec2(.06711056,.00583715))))-.5; o=vec4(c+d/255.,1.); }"""
