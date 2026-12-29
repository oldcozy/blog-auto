"""블록 장면의 셰이더 세 벌: 표면(SURFACE) → 빛(LIGHT, 그 뒤 고르기 SMOOTH) → 마무리(FINISH).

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
vec3 sky(vec3 d){ return mix(sky_low,sky_high,clamp(d.y*.8+.35,0.,1.)); }
vec3 ray(vec2 pixel,vec2 full){ vec2 u=(2.*pixel-full)/full.y-lens; return normalize(u.x*right+u.y*up+focal*ahead); }
"""

SURFACE = TRACE + """
out vec4 o;
void main(){ vec3 d=ray(gl_FragCoord.xy,size); Hit h; o=vec4(0.,0.,0.,-1.); if(trace(eye,d,1e4,false,true,h)) o=vec4(normal(h),h.t); }"""

LIGHT = TRACE + """
uniform sampler2D surface; uniform int first,last,total; out vec4 o;
vec3 cosine(vec3 n,vec2 u){ float a=6.2831853*u.x,r=sqrt(u.y); vec3 t=normalize(abs(n.y)<.9?cross(n,vec3(0.,1.,0.)):cross(n,vec3(1.,0.,0.))),b=cross(n,t); return normalize(t*cos(a)*r+b*sin(a)*r+n*sqrt(max(1.-u.y,1e-4))); }
vec3 toward(vec2 u){ float a=6.2831853*u.x,r=sqrt(u.y)*sun_wide; vec3 t=normalize(cross(sun,vec3(0.,0.,1.))),b=cross(sun,t); return normalize(sun+(t*cos(a)+b*sin(a))*r); }
vec2 even(float k,vec2 off){ return fract(off+k*vec2(.7548776662466927,.5698402909980532)); }
void main(){ vec4 g=texelFetch(surface,ivec2(gl_FragCoord.xy),0); o=vec4(0.); if(g.w<0.) return;
  ivec2 c=ivec2(gl_FragCoord.xy)&3; int turn=((c.x^c.y)&1)*8+(c.y&1)*4+(((c.x^c.y)>>1)&1)*2+((c.y>>1)&1);  // 4×4 안의 차례(바이어 무늬)
  vec3 n=g.xyz,p=eye+ray(gl_FragCoord.xy,size)*g.w; p+=n*(1e-3+4e-4*g.w); Hit h;
  for(int s=first;s<last;s++){ float k=float(s*16+turn); vec2 a=even(k,vec2(.5)),b=even(k,vec2(.13,.71));
    vec3 l=toward(a); if(dot(n,l)>0.&&!trace(p,l,1e3,true,false,h)) o.a+=1.;
    vec3 w=vec3(1.),d=cosine(n,b),q=p;
    for(int j=0;j<2;j++){ if(!trace(q,d,1e3,false,false,h)){ o.rgb+=w*sky(d); break; }
      vec4 col=row(4,h.id); int mat=int(col.w+.5); if(mat==4){ o.rgb+=w*col.rgb*1.6; break; }
      vec3 m=normal(h); q=q+d*h.t+m*2e-3; w*=min(col.rgb,vec3(.9)); Hit z; float f=dot(m,sun);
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
layout(location=0) out vec4 o; layout(location=1) out vec4 front; bool near_;  // front: 화면 앞에 걸치는 것만 따로(흐리게 할 몫)
float hash(vec2 p){ vec3 a=fract(vec3(p.xyx)*.1031); a+=dot(a,a.yzx+33.33); return fract((a.x+a.y)*a.z); }
float noise(vec2 p){ vec2 i=floor(p),f=fract(p); f=f*f*(3.-2.*f); return mix(mix(hash(i),hash(i+vec2(1.,0.)),f.x),mix(hash(i+vec2(0.,1.)),hash(i+1.),f.x),f.y); }
vec3 skin(vec3 c,int mat,vec3 w,vec3 n,float far){ float near=exp(-far*.05);
  if(mat==1){ vec2 q=w.xz; float width=.3,a=floor(q.x/width),b=(q.y+a*1.37)/2.4,u=fract(q.x/width),v=fract(b); vec2 e=vec2(min(u,1.-u)*width,min(v,1.-v)*2.4);
    c*=(.88+.17*hash(vec2(a,floor(b))))*mix(.72,1.,smoothstep(.002,.009,min(e.x,e.y)))*(.97+.05*noise(vec2(q.x*38.,q.y*2.6+a*9.))); }
  else if(mat==5) c*=mix(1.,(.82+.2*noise(w.xz*1.7)+.16*noise(w.xz*13.)),near);
  else if(mat==6){ vec2 q=fract(w.xz/.55),e=min(q,1.-q)*.55; vec2 i=floor(w.xz/.55); c*=(mod(i.x+i.y,2.)<.5?1.:.9)*mix(.8,1.,smoothstep(.003,.012,min(e.x,e.y))); }
  else if(mat==7) c*=mix(1.,.93+.12*noise(w.xz*46.),near);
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
vec3 film(vec3 c){ return (c*(2.51*c+.03))/(c*(2.43*c+.59)+.14); }
vec3 colour(vec3 d,int k){ Hit h; near_=false; if(!trace(eye,d,1e4,false,true,h)) return mix(back_low,back_high,smoothstep(-.02,.55,d.y));
  near_=row(3,h.id).w>15.5; vec3 n=normal(h),w=eye+d*h.t; vec4 c=row(4,h.id); int mat=int(c.w+.5); if(mat==4) return c.rgb;
  vec4 l=lit(w,n); vec3 base=skin(c.rgb,mat,w,n,h.t); float f=max(dot(n,sun),0.); vec3 half_=normalize(sun-d); float edge=pow(max(1.-max(dot(n,-d),0.),0.),3.),spec=max(dot(n,half_),0.);
  vec3 out_=base*(l.rgb+sun_color*f*l.a);
  if(mat==2){ vec2 u=fract(vec2(.5)+float(k)*vec2(.7548776662,.5698402909))*2.-1.; vec3 r=normalize(reflect(d,n)+.16*(right*u.x+up*u.y)); if(dot(r,n)<0.) r=reflect(r,n); Hit z; vec3 seen=sky(r)*.9;
    if(trace(w+n*2e-3,r,1e3,false,false,z)){ vec3 m=normal(z); seen=row(4,z.id).rgb*(sky(m)*.55+sun_color*max(dot(m,sun),0.)*.55); }
    out_=out_*.5+seen*mix(base,vec3(1.),.45)*.62+sun_color*l.a*pow(spec,60.)*.9; }
  else if(mat==3) out_+=(l.rgb+sun_color*l.a*.4)*edge*.13;
  else if(mat==0) out_+=sun_color*l.a*f*pow(spec,48.)*.1+l.rgb*edge*.05;
  return mix(out_,haze,1.-exp(-pow(h.t/haze_far,2.))); }
void main(){ o=vec4(0.); front=vec4(0.); for(int k=first;k<last;k++){ vec2 j=fract(vec2(.5)+float(k)*vec2(.7548776662,.5698402909));
    vec3 c=min(colour(ray(gl_FragCoord.xy-.5+j,size),k),vec3(6.))*exposure; float m=max(max(c.r,c.g),max(c.b,1e-4)); c=mix(film(c),c/m*film(vec3(m)),.72); c=clamp(c,0.,1.); o.rgb+=c; if(near_) front+=vec4(c,1.); }  // 빛깔이 바래거나 노랗게 밀리지 않게 색조를 지켜 누른다
  o/=float(total); front/=float(total); }"""

SHOW = """#version 330
uniform sampler2D light,front; uniform vec2 size; uniform float blur; out vec4 o;
vec3 soft(ivec2 p){ // 화면 앞에 걸치는 것만 둥글게 번지게 하고, 그 뒤는 또렷하게 둔다
  vec3 all=texelFetch(light,p,0).rgb; if(blur<=0.) return all; vec4 a=texelFetch(front,p,0),n=vec4(0.); vec3 b=vec3(0.); ivec2 end=ivec2(size)-1;
  for(int i=0;i<48;i++){ float r=sqrt((float(i)+.5)/48.)*blur,w=float(i)*2.3999632; ivec2 q=clamp(p+ivec2(round(r*vec2(cos(w),sin(w)))),ivec2(0),end); vec4 f=texelFetch(front,q,0); n+=f; b+=texelFetch(light,q,0).rgb-f.rgb; }
  n/=48.; b/=48.; if(n.a<=0.) return all;
  vec3 back=mix((all-a.rgb)/max(1.-a.a,.02),b/max(1.-n.a,.02),smoothstep(.2,.8,a.a)); return n.rgb+(1.-n.a)*max(back,0.); }
void main(){ ivec2 p=ivec2(gl_FragCoord.xy); vec2 v=gl_FragCoord.xy/size*2.-1.; vec3 c=soft(ivec2(p.x,int(size.y)-1-p.y));
  c=pow(c,vec3(1./2.2))*(1.-.1*clamp(v.x*v.x*.6+v.y*v.y*.7-.35,0.,1.)); float d=fract(52.9829189*fract(dot(gl_FragCoord.xy,vec2(.06711056,.00583715))))-.5; o=vec4(c+d/255.,1.); }"""
