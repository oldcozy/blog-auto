"""정리된 레시피 → 셰이더 한 벌(글자 + 넣을 마스크·길·그림). GL을 부르지 않아 GPU 없이도 시험할 수 있다.

효과의 식은 메인이 도로 편·라면 편에서 눈으로 확인한 것(이슈 #127 댓글)을 자리와 초에 묶이지 않게 바꾼 것이다.
- 시간은 T(초)로만 흐르게 한다. 장면이 1.5초든 9초든 물의 빠르기가 같다. t(0~1)는 카메라와 '언제'에만 쓴다.
- 제곱은 pow(x,2.)가 아니라 sq(x)로 쓴다. 음수의 pow는 GLSL에서 정해지지 않은 값이라 드라이버에 따라 검은 점이 된다.
- 물은 길 좌표(U)에서 -T*빠르기로만 민다. 무늬 두 장을 번갈아 섞는 방식은 물이 되돌아오는 것처럼 보여 쓰지 않는다
  (stream의 액체만 예외: 그림의 결을 짧게 밀어 섞고, 그 위에 앞으로만 가는 결을 얹어 되돌아오는 느낌을 덮는다).
- 뒤 그림(reveal)은 pic·soft를 '지금 그 자리에 보이는 그림'으로 바꿔 넣는다. 그래서 어느 효과·custom이 그림을 다시 읽어도 앞뒤가 섞이지 않는다.
"""

import copy
import math

import cv2
import numpy as np

from . import camera as cam
from . import geom
from . import recipe as recipes
from . import roadway

VERTEX = "#version 330\nin vec2 v; out vec2 uv; void main(){uv=v*.5+.5;gl_Position=vec4(v,0,1);}"

HEAD = """#version 330
uniform sampler2D img,plt,dep; uniform sampler2DArray msk,fld; uniform float t,D,lod0; uniform vec2 S;
uniform float cz,cB; uniform vec2 cf,cC,cmv; in vec2 uv; out vec4 o;
float h1(vec2 p){p=fract(p*vec2(123.34,456.21));p+=dot(p,p+45.32);return fract(p.x*p.y);}
float ns(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(h1(i),h1(i+vec2(1,0)),f.x),mix(h1(i+vec2(0,1)),h1(i+vec2(1,1)),f.x),f.y);}
float fbm(vec2 p){float a=.5,s=0.;for(int i=0;i<5;i++){s+=a*ns(p);p=p*2.03+17.1;a*=.5;}return s;}
float rid(vec2 p){return 1.-abs(2.*ns(p)-1.);}
float sq(float x){return x*x;}
float ease(float x){return x*x*(3.-2.*x);}
float P(float a,float b){return ease(clamp((t-a)/(b-a),0.,1.));}
float K(int i,vec2 s){return texture(msk,vec3(s,float(i))).r;}
vec4 F(int i,vec2 s){return texture(fld,vec3(s,float(i)));}
vec3 pic(vec2 s){return textureLod(plt,s,lod0).rgb;}
vec3 soft(vec2 s,float l){return textureLod(plt,s,max(l,lod0)).rgb;}
float lum(vec2 s,float l){return dot(soft(s,l),vec3(.3,.59,.11));}
float hd;
"""

PIC = """vec3 pic(vec2 s){return textureLod(plt,s,lod0).rgb;}
vec3 soft(vec2 s,float l){return textureLod(plt,s,max(l,lod0)).rgb;}
"""
assert PIC in HEAD
# rx: 드러난 정도(0~1), rf: 경계의 자리(px), rd: 그 자리까지의 거리(px), rv: 그 자리에서 뒤 그림이 보이는 정도
PIC_TWO = """uniform sampler2D aft;
float rx(){float x=clamp((t-%(a)s)/%(span)s,0.,1.);return .5*(x+ease(x));}
float rf(){return mix(%(lo)s,%(hi)s,rx());}
float rd(vec2 q){return %(far)s;}
float rv(vec2 s){if(t<=%(a)s)return 0.;float k=K(%(k)d,s);if(k<.004||t>=%(b)s)return k;float e=rf();return k*(1.-smoothstep(e-9.,e+9.,rd(s*S)));}
vec3 two(vec2 s,float l){float r=rv(s);if(r<=0.)return textureLod(plt,s,l).rgb;vec3 b=textureLod(aft,s,l).rgb;return r>=1.?b:mix(textureLod(plt,s,l).rgb,b,r);}
vec3 pic(vec2 s){return two(s,lod0);}
vec3 soft(vec2 s,float l){return two(s,max(l,lod0));}
"""

CAM_FLAT = """vec2 cam(){ hd=texture(dep,(uv-.5)/cB+cC).g; return ((uv-.5-cf)/(1.+cz*.5)+cf)/cB+cC; }
"""
CAM_DEEP = """vec2 cam(){ vec2 p=uv-.5; float prev=1.; hd=0.;
  for(int i=0;i<=%(steps)d;i++){float q=1.-float(i)/%(steps)d.; vec2 c=((p-cf-cmv*(q-.4))/(1.+cz*q)+cf)/cB+cC; if(texture(dep,c).r>=q){float lo=q,hi=prev;
    for(int j=0;j<5;j++){float m=.5*(lo+hi);vec2 k=((p-cf-cmv*(m-.4))/(1.+cz*m)+cf)/cB+cC;if(texture(dep,k).r>=m)lo=m;else hi=m;} hd=lo;break;} prev=q;}
  vec2 r=((p-cf-cmv*(hd-.4))/(1.+cz*hd)+cf)/cB+cC; hd=texture(dep,r).g; return r;}
"""

WATER = """
float wh(float U,float V,float T,float sp){ float w=1.3*(fbm(vec2(U*.55-T*sp*.55,V*.8))-.5); float a=fbm(vec2(U*.75-T*sp,V*2.1+w*2.)),b=rid(vec2(U*1.5-T*sp*1.55+7.,V*4.6+w*4.)),c=rid(vec2(U*3.1-T*sp*2.1,V*9.+w*7.)); return a*.55+b*.30+c*.15; }
vec3 water(vec2 s,vec4 f,float T,float sp,float foam,vec3 tint,float clear,float px){ float U=f.x,V=f.y,e=.05; float h0=wh(U,V,T,sp),hu=wh(U+e*2.,V,T,sp)-h0,hv=wh(U,V+e,T,sp)-h0; vec2 tg=vec2(cos(f.z),sin(f.z)),n=tg*hu*.5+vec2(-tg.y,tg.x)*hv;
  vec3 st=soft(s+n*46.*px/S,3.2),sh=pic(s+n*30.*px/S); vec3 c=mix(st,sh,clear)*tint; float sl=dot(normalize(vec3(-n*5.,1.)),normalize(vec3(-.35,-.6,.62))); c*=.72+.55*sl; float sp1=pow(max(sl,0.),22.); c+=vec3(.80,.88,.95)*sp1*.55;
  float fo=smoothstep(.60,.86,h0+.22*(1.-abs(V))-.06)*foam; return mix(c,vec3(.88,.92,.95),fo*.72); }
"""

BLUR = """
vec3 blurred(vec2 s,float r){ vec3 a=vec3(0);float n=0.; for(int i=0;i<40;i++){float k=sqrt((float(i)+.5)/40.),g=float(i)*2.39996; vec3 c=soft(s+vec2(cos(g),sin(g))*k*r/S,log2(max(r*.25,1.))); float w=.4+dot(c,c); a+=c*w;n+=w;} return a/n; }
"""


def f(value):
    """GLSL 실수. 지수 표기나 정수 모양이 섞이지 않게."""
    return f"({float(value):.5f})"


def v2(p):
    return f"vec2({f(p[0])},{f(p[1])})"


def v3(p):
    return f"vec3({f(p[0])},{f(p[1])},{f(p[2])})"


class Plan:
    """셰이더 글자와 그 재료. engine이 GL에 올린다."""

    def __init__(self, canvas, recipe, seconds, depth=None, steps_max=96, after=None):
        """after: 뒤 그림(canvas.image와 같은 크기의 BGR). reveal이 없으면 쓰지 않는다."""
        self.canvas, self.recipe, self.seconds = canvas, recipe, float(seconds)
        self.masks, self.fields = [], []
        self.sprites, self.grains = [], []  # 프레임마다 CPU에서 자리를 계산해 넣는 것
        self.plate = None  # 물체를 오려 낸 뒤의 그림(없으면 원본 그대로)
        self.helpers, self.functions, self.warp, self.color, self.air = [], [], [], [], []
        self.late = []  # 다른 효과 위에 얹는 것(드러나는 경계의 빛줄기)
        self.after, self.revealed = after, None  # 뒤 그림, 뒤 그림이 보일 자리(0~1)
        self.pic_text = PIC
        self.pic_needed = set()
        self.base = "pic(s)"
        self.warnings = []
        H, W = canvas.h, canvas.w
        raw = np.full((H // 4, W // 4), .5, "f4") if depth is None else depth.astype("f4")
        self.flat = depth is None or recipe["parallax"] <= 0
        self.raw = raw
        camera = dict(recipe["camera"])
        fx, fy = canvas.pt(camera["focus"])
        camera["focus"] = [min(max(fx / W, 0), 1), min(max(fy / H, 0), 1)]
        camera["pan"] = [camera["pan"][0] * canvas.scale_x / W, camera["pan"][1] * canvas.scale_y / H]
        self.camera, self.zoom = camera, cam.base_zoom(camera)
        self.prepare_sprites()
        self.depth = np.dstack([.5 + (self.raw - .5) * recipe["parallax"], self.raw]).astype("f4")
        self.prepare_reveal()
        for i, effect in enumerate(recipe["effects"]):
            getattr(self, "fx_" + effect["type"])(i, effect)
        self.fragment = self.assemble(steps_max)

    # ---- 재료
    def mask(self, value):
        self.masks.append(geom.to_byte(value))
        return len(self.masks) - 1

    def field(self, path):
        self.fields.append(path.field(self.canvas.w, self.canvas.h))
        return len(self.fields) - 1

    def window(self, e, fade=.08):
        """효과가 켜져 있는 정도. 처음·끝이 장면 끝과 같으면 그대로 켜 둔다."""
        parts = []
        if e["start"] > 0:
            parts.append(f"smoothstep({f(e['start'])},{f(e['start'] + fade)},t)")
        if e["end"] < 1:
            parts.append(f"(1.-smoothstep({f(e['end'] - fade)},{f(e['end'])},t))")
        return "*".join(parts) or "1."

    def need(self, name, text):
        if name not in self.pic_needed:
            self.pic_needed.add(name)
            self.helpers.append(text)

    def bounds(self, mask):
        """마스크가 있는 네모(px). 밖에서는 반복 계산을 건너뛴다."""
        ys, xs = np.where(mask[::4, ::4] > .02)
        if not len(xs):
            return None
        return xs.min() * 4 - 4, ys.min() * 4 - 4, xs.max() * 4 + 8, ys.max() * 4 + 8

    def inside(self, box, pad=0):
        x0, y0, x1, y1 = box
        return f"q.x>{f(x0 - pad)}&&q.x<{f(x1 + pad)}&&q.y>{f(y0 - pad)}&&q.y<{f(y1 + pad)}"

    # ---- 속이 드러남
    def prepare_reveal(self):
        """뒤 그림이 보일 자리를 다른 효과보다 먼저 정한다(stream이 어느 그림 위인지 알아야 한다)."""
        i, e = next(((i, e) for i, e in enumerate(self.recipe["effects"]) if e["type"] == "reveal"), (0, None))
        if e is None or self.after is None:
            self.after = None
            return
        c = self.canvas
        self.after = geom.match_tone(c.image, self.after)
        mask = geom.reveal_mask(c, self.after, e)
        ys, xs = np.where(mask[::2, ::2] > .5)
        if len(xs) < 50:
            self.warnings.append(f"effects[{i}](reveal): 그 자리에서 앞뒤 그림이 다른 곳이 없어 건너뜀")
            self.after = None
            return
        xs, ys = xs * 2., ys * 2.
        if e["shape"] == "spread":
            x, y = c.pt(e["from"]) if "from" in e else ((xs.min() + xs.max()) / 2, (ys.min() + ys.max()) / 2)
            far, spots = f"length(q-{v2((x, y))})", np.hypot(xs - x, ys - y)
        else:
            a = math.radians(e["angle"])
            far, spots = f"dot(q,{v2((math.cos(a), math.sin(a)))})", xs * math.cos(a) + ys * math.sin(a)
        a, b = e["at"]
        self.revealed = mask
        self.pic_text = PIC_TWO % {"a": f(a), "b": f(b), "span": f(b - a), "lo": f(spots.min() - 30), "hi": f(spots.max() + 30), "far": far,
                                   "k": self.mask(mask)}
        gain = e["strength"] / .6
        # 빠르게 지나가면 겹쳐 그린 표본이 두세 줄로 갈라져 보이므로, 한 프레임에 가는 거리만큼 굵게
        core = min(max(4.0, .17 * (spots.max() - spots.min() + 60) / max((b - a) * self.seconds * 30, 1)), 14.0)
        # 빛은 넓게 드러나는 곳에만: 손가락 사이 같은 좁은 틈까지 번쩍이면 손이 달라진 것처럼 보인다
        lit = cv2.morphologyEx((mask > .5).astype(np.uint8), cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (81, 81)))
        lit = self.mask(cv2.GaussianBlur(cv2.erode(lit, np.ones((13, 13), np.uint8)).astype("f4"), (0, 0), 5))
        # 가는 빛줄기와 그 둘레의 번짐, 걷힌 껍데기 바로 뒤에 지는 그늘
        self.late.append(f"""if(t>{f(a)}&&t<{f(b)}){{ float k=K({lit},s); if(k>.004){{ float u=rd(q)-rf(),x=rx(); k*=smoothstep(0.,.08,x)*(1.-smoothstep(.92,1.,x));
  c*=1.-.32*k*exp(-sq((u+20.)/13.)); c+={v3(e['tint'])}*k*{f(gain)}*({f(3 / core)}*exp(-sq(u/{f(core)}))+.22*exp(-sq(u/26.))); }} }}""")

    def fx_reveal(self, i, e):
        pass  # prepare_reveal에서 끝났다

    # ---- 관 속의 흐름
    def fx_stream(self, i, e):
        c = self.canvas
        path = geom.recipe_path(c, e["path"])
        inside = [self.revealed[int(y), int(x)] for x, y, _ in path.o[::8] if 0 <= x < c.w and 0 <= y < c.h] if self.revealed is not None else []
        deep = bool(inside) and float(np.mean(inside)) > .5  # 드러난 속에서 흐른다: 색도 뒤 그림에서 고르고, 드러나기 전에는 안 보인다
        place = c
        if deep:
            place = copy.copy(c)
            place.image = self.after
        mask = geom.region(place, {k: v for k, v in e.items() if k != "color"}, 2.0, path)
        if mask.max() < .05:
            return self.empty(i, e)
        if "color" in e:
            only = geom.color_mask(place.image, e["color"])
            # 액체에 비친 빛이 구멍으로 남지 않게 메운다
            only = cv2.GaussianBlur(cv2.morphologyEx(only, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))), (0, 0), 1.2)
            if (only * mask).sum() > .06 * mask.sum():
                mask = mask * only
            else:
                self.warnings.append(f"effects[{i}](stream): 길 위에 그 색이 거의 없어 색 조건을 빼고 그림")
        k = self.mask(mask)
        field, length = path.stream_field(c.w, c.h)
        self.fields.append(field)
        g = len(self.fields) - 1
        speed, gain, light = 150 * e["speed"], e["strength"] / .6, e["light"]
        reach = head = ""
        if "fill_at" in e:
            a, b = e["fill_at"]
            # 앞머리: 가운데가 조금 앞서고 찰랑거린다. 25px에 걸쳐 부드럽게. 길 끝의 둥근 자리(반너비만큼 더 나감)까지 비우고 채운다
            tail, tip = (45 + 1.2 * float(path.o[n, 2]) for n in (0, -1))
            reach = f"""float H=mix({f(-tail)},{f(length + tip)},clamp((t-{f(a)})/{f(b - a)},0.,1.)),hu=U+13.*V*V+9.*(ns(vec2(V*2.+3.,T*4.))-.5); full=1.-smoothstep(H-12.5,H+12.5,hu);"""
            head = f"w+={v3(e['tint'])}*{f(.9 * light)}*exp(-sq((hu-H+8.)/16.))*step(t,{f(b)});"
        if e["style"] == "liquid":
            # 그림의 결을 길 방향으로 짧게(±40px) 밀고, 반 주기 어긋난 두 장을 삼각파로 섞어 끊김을 없앤다. 관 밖을 읽게 되면 제자리 색으로
            # (가장자리에서 반만 섞으면 관 밖의 색이 가는 줄로 비친다)
            flow = f"""vec2 d={f(speed * .55)}*G/S; float a=fract(T/.55),b=fract(T/.55+.5); vec2 sa=s-d*(a-.5),sb=s-d*(b-.5); vec3 here=pic(s);
  vec3 w=mix(mix(here,pic(sb),smoothstep(.8,.99,K({k},sb))),mix(here,pic(sa),smoothstep(.8,.99,K({k},sa))),1.-abs(2.*a-1.)); float go=U-T*{f(speed)}; float n=.65*ns(vec2(go/95.,V*2.6+7.))+.35*ns(vec2((go-T*{f(speed * .3)})/38.,V*5.));
  w*=1.+{f(.2 * gain)}*(n-.5); w+={v3(e['tint'])}*{f(.55 * light * gain)}*pow(ns(vec2(go/60.+31.,V*3.4)),7.);"""
            empty = "vec3(dot(here,vec3(.3,.59,.11)))*(.16+.12*V*V)+here*.05"
        elif e["style"] == "air":
            flow = f"""vec3 w=c; float go=U-T*{f(speed * 1.6)}; float n=ns(vec2(go/150.,V*3.+7.))*.6+ns(vec2(go/70.+9.,V*6.))*.4; w*=1.+{f(.3 * gain * light)}*(n-.5); w+={v3(e['tint'])}*{f(.8 * light * gain)}*pow(n,5.);"""
            empty = "c"
        else:
            flow = f"""vec3 w=c; float go=(U-T*{f(speed * 2.2)})/150.,id=floor(go),x=(fract(go)-.5+.3*(h1(vec2(id,2.))-.5))*150.,z=V-.5*(h1(vec2(id,5.))-.5);
  w+={v3(e['tint'])}*{f(light * gain)}*(.12+1.7*exp(-sq(x/9.)-sq(z/.4))+.5*exp(-sq(x/38.)-sq(z/.9)));"""
            empty = "c*.62"
        gate = "*rv(s)" if deep else ""
        self.color.append(f"""{{ float k=K({k},s)*{self.window(e)}{gate}; if(k>.004){{ vec4 f=F({g},s); float U=f.x,V=f.y,full=1.; vec2 G=normalize(f.zw+1e-5); {reach}
  {flow} w=mix({empty},w,full); {head} c=mix(c,w,k); }} }}""")

    # ---- 흐르는 물
    def fx_flow(self, i, e):
        self.need("water", WATER)
        path = geom.recipe_path(self.canvas, e["path"])
        k, g = self.mask(geom.region(self.canvas, e, 2.5)), self.field(path)
        half = float(np.median(path.o[:, 2]))
        length, amount = path.length, .55 + .45 * e["strength"]
        # 물이 화면 안에서 시작·끝나면 서서히, 화면 밖으로 이어지면 끝까지
        lead = min(1.2, length * .2)
        x, y, _, _ = path.at(0.0)
        head = f"smoothstep(0.,{f(lead)},f.x)" if 2 < x < self.canvas.w - 2 and 2 < y < self.canvas.h - 2 else "1."
        x, y, _, _ = path.at(length)
        tail = (f"(1.-smoothstep({f(length - lead)},{f(length - lead * .2)},f.x+.35*f.y*step(abs(f.y),1.5)))"
                if 2 < x < self.canvas.w - 2 and 2 < y < self.canvas.h - 2 else "1.")
        if e["arrive"] > 0:
            front = f"{f(length + 2)}*clamp((t-{f(e['start'])})/{f(e['arrive'])},0.,1.)"
            reach = f"(1.-smoothstep({front}-1.4,{front},f.x+.5*(ns(vec2(f.y*3.,T))-.5)))"
            on = "1." if e["end"] >= 1 else f"(1.-smoothstep({f(e['end'] - .08)},{f(e['end'])},t))"
        else:
            reach, on = "1.", self.window(e)
        trickle = e["style"] == "trickle" or (e["style"] == "auto" and half < 13)
        # 뭉게뭉게한 무늬가 너비에 비례하므로, 넓은 물에서도 굴절이 과하지 않게 px로 줄인다
        px = min(1.0, half / 40)
        if not trickle:
            self.color.append(f"""{{ vec4 f=F({g},s); if(abs(f.y)<3.){{ float on={on}*{reach}; float k=K({k},s);
  float ed=.25*(fbm(vec2(f.x*1.3-T*1.6*{f(e['speed'])},f.y*.5))-.5); float m=(1.-smoothstep(.72,1.12,abs(f.y)+ed))*{head}*{tail}*on;
  float wt=(1.-smoothstep(1.,2.4,abs(f.y)))*{head}*{tail}*on*{f(e['wet'])}; c*=1.-.38*wt*mix(.35,1.,1.-k*m); c+=vec3(.6,.72,.82)*wt*(1.-m)*pow(ns(q*.07+vec2(-T*.6,0.)),7.)*.6;
  if(m*k>.003){{ vec3 wc=water(s,f,T,{f(2.6 * e['speed'])},{f(e['foam'] * 1.5)},{v3(e['tint'])},{f(e['clear'])},{f(px)}); c=mix(c,wc,m*k*{f(amount)}); }} }} }}""")
            return
        size = max(half, 3.0)
        scale = size / 7  # 시험 코드의 물줄기 반너비 7px 기준
        self.color.append(f"""{{ vec4 f=F({g},s); if(f.w<{f(max(6, 110 / size))}){{ float ww={on}*{reach}*{head}*K({k},s); float U=f.x,sp={f(e['speed'])};
  float wet=ww*exp(-sq(f.w*{f(.13 * scale)}*(1.+.5*fbm(q*.03))))*{f(e['wet'])}*{tail}; c*=1.-.62*wet; c+=vec3(.55,.62,.70)*wet*pow(ns(q*.40),10.)*.9;
  float V=f.y+.9*(ns(vec2(U*.22,T*.7))-.5), thin=.36+.52*ns(vec2(U*.13-T*3.2*sp,2.)); float body=step(f.w,1.9)*(1.-smoothstep(thin*.7,thin*1.25,abs(V)))*ww*{tail};
  vec2 nn=vec2(-sin(f.z),cos(f.z))*V; vec3 rf=pic(s-nn*{f(9 * min(scale, 2))}/S+vec2(0.,6.*(ns(vec2(U*.5-T*7.*sp,1.))-.5))/S); float sh=smoothstep(-.9,.1,V)*(1.-smoothstep(.1,.6,V));
  vec3 wc=rf*.92+vec3(.70,.80,.90)*(.10+.42*sh*sq(ns(vec2(U*.30-T*5.5*sp,V*.6))));
  float ph=U*.085-T*1.25*sp,id=floor(ph),fp=fract(ph)-.5; float bd=length(vec2(fp*11.,V*.75)); float bead=(1.-smoothstep(.55,1.,bd))*step(f.w,1.9)*step(.5,h1(vec2(id,3.)))*ww*{tail};
  wc=mix(wc,rf*1.05+vec3(.85,.93,1.)*(.10+.7*exp(-sq(length(vec2(fp*11.+.3,V*.75+.3))*3.))),bead); c=mix(c,wc*mix(vec3(1.),{v3(e['tint'])},.6),max(body*.82,bead*.9)*{f(amount)}); }} }}""")

    def fx_fall(self, i, e):
        on, sp = self.window(e), e["speed"]
        if "path" not in e:
            mask = geom.region(self.canvas, e, 3)
            box = self.bounds(mask)
            if box is None:
                return self.empty(i, e)
            k = self.mask(mask)
            x0, y0, x1, y1 = box
            self.color.append(f"""if({self.inside(box)}){{ float k=K({k},s)*{on}*{f(e['strength'] / .6)}; float a=rid(vec2(q.x*.09+q.y*.02,q.y*.022-T*5.5*{f(sp)})),b=rid(vec2(q.x*.21+3.,q.y*.034-T*7.4*{f(sp)}));
  c=mix(c,c*{v3(e['tint'])},.4*k); c+=vec3(.66,.74,.80)*k*(pow(a,3.)*.62+pow(b,5.)*{f(.5 * e['foam'])}); }}""")
            self.drops(x0, x1, y0 + (y1 - y0) * .5, y1, e, on, seed=i)
            return
        self.need("water", WATER)
        path = geom.recipe_path(self.canvas, e["path"])
        k, g = self.mask(geom.region(self.canvas, e, 2.5)), self.field(path)
        n = path.length
        x, y, w, _ = path.at(n)
        end = min(.8, n * .15)
        # 내려갈수록 빨라진다: 무늬 좌표를 뒤로 갈수록 늘인다(기울기 1 → 0.34)
        self.color.append(f"""{{ vec4 f=F({g},s); if(abs(f.y)<2.){{ float U=f.x*(1.-.33*clamp(f.x/{f(n)},0.,1.)); vec4 a=vec4(U,f.yzw); float on={on}*K({k},s);
  float m=(1.-smoothstep(.72,1.05,abs(f.y)+.3*(fbm(vec2(U*1.1-T*3.*{f(sp)},f.y))-.5)))*smoothstep(0.,{f(end)},f.x)*(1.-smoothstep({f(n - end * .5)},{f(n + .1)},f.x))*on;
  if(m>.003) c=mix(c,water(s,a,T,{f(4.6 * sp)},{f(e['foam'] * 1.2)},{v3(e['tint'])},.30,{f(min(1, w / 30))}),m*{f(.6 + .4 * e['strength'])}); }} }}""")
        if e["splash"] > 0:
            r = w * 3.4
            self.color.append(f"""{{ vec2 pd=(q-{v2((x, y))})*vec2(1.,2.1); float pr=length(pd); if(pr<{f(r)}){{ vec2 dir=pd/max(pr,1.); float u=pr*{f(34 / max(w, 6))}; float n1=fbm(vec2(atan(pd.y,pd.x)*2.5,u*.030-T*2.4)),n2=fbm(q*.035+vec2(-T*.5,T*.9)); float wv=sin(u*.16-T*11.+n2*7.);
  vec2 ro=dir*(wv*3.2+(n1-.5)*14.)+(n2-.5)*10.; vec3 bc=mix(soft(s+ro/S,2.4),pic(s+ro/S),.5); bc*=.95+.12*wv; float fo=smoothstep(.46,.78,n1*.6+n2*.5+.34*exp(-u*.02)-.05); bc=mix(bc,vec3(.86,.92,.95),fo*exp(-u*.012)*.85);
  c=mix(c,bc,(1.-smoothstep(.35,1.,pr/{f(r)}))*{f(e['splash'])}*{on}); }} }}""")
            self.drops(x - w, x + w, y, y + w * .4, e, on, seed=i, big=w / 34)

    def drops(self, x0, x1, y0, y1, e, on, seed, big=1.0):
        """튀는 물방울(위로 솟았다 떨어짐)."""
        amount = e["splash"]
        if amount <= 0:
            return
        big = min(max(big, .5), 1.6)
        pad = 90 * big
        self.color.append(f"""if({self.inside((x0, y0, x1, y1), pad)}){{ for(int i=0;i<18;i++){{float k=float(i)+{f(seed * 31)},cy=T*(1.5+h1(vec2(k,1.)))*{f(e['speed'])}+h1(vec2(k,2.))*4.,p=fract(cy),sd=floor(cy);
  vec2 b=vec2(mix({f(x0)},{f(x1)},h1(vec2(k,sd))),mix({f(y0)},{f(y1)},h1(vec2(k,sd+4.)))); b+=vec2((h1(vec2(k,sd+8.))-.5)*80.*p,-(60.+70.*h1(vec2(k,sd+3.)))*2.4*p*(1.-p))*{f(big)}; float d=length(q-b)/{f(big)};
  c+=vec3(.78,.86,.92)*(1.-smoothstep(1.,3.2,d))*(1.-p)*{f(.9 * amount)}*{on};}} }}""")

    # ---- 비·물결·물방울
    def fx_rain(self, i, e):
        on = self.window(e)
        gain = e["strength"] / .6
        slope = math.tan(math.radians(e["angle"]))
        if any(key in e for key in ("polygon", "box", "color")):
            mask = geom.region(self.canvas, e, 8)
            box = self.bounds(mask)
            if box is None:
                self.empty(i, e)
            else:
                k = self.mask(mask)
                y0, y1 = box[1], max(box[3], box[1] + 60)
                self.warp.append(f"""if({self.inside(box)}){{ float road=K({k},s)*{on}; if(road>.01){{ vec2 off=vec2(0.);
  for(int i=0;i<4;i++){{ float sc=mix(34.,110.,clamp((q.y-{f(y0)})/{f(y1 - y0)},0.,1.))*(1.+float(i)*.37); vec2 g=vec2(q.x,q.y*2.3)/floor(sc/12.+1.)/12.+float(i)*7.3; vec2 id=floor(g),fr=fract(g)-.5; float cyc=T*1.15*{f(e['speed'])}+h1(id)*7.,ph=fract(cyc),ex=step({f(.75 - .5 * e['strength'])},h1(id+floor(cyc)*1.7));
    vec2 cc=(vec2(h1(id+3.1+floor(cyc)),h1(id+8.3+floor(cyc)))-.5)*.4; float d=length(fr-cc),rr=ph*.28,w=exp(-sq((d-rr)*34.))*(1.-ph)*(1.-ph)*ex; off+=normalize(fr-cc+1e-4)*w*5.; shine+=w*.13*road*{f(gain)}; }} s+=off*road*{f(min(gain, 1.3))}/S; q=s*S; }} }}""")
        self.air.append(f"""{{ float rn=0.; for(int i=0;i<3;i++){{float z=1.+float(i)*.8; vec2 g=vec2((uv.x+uv.y*{f(slope * 1.78)})*46.*z,uv.y*3.2*z-T*(7.+2.*float(i))*{f(e['speed'])}); float cx=floor(g.x),y=g.y+h1(vec2(cx,float(i)))*9.; float fx=abs(fract(g.x)-.5),fy=1.-fract(y);
  rn+=step({f(.9 - .27 * e['strength'])},h1(vec2(cx,floor(y))+float(i)))*(1.-smoothstep(.02,.10,fx))*smoothstep(0.,.3,fy)*(1.-smoothstep(.5,.75,fy))/z;}} c+=vec3(.8,.87,.95)*rn*{f(.17 * gain)}*{on}; }}""")

    def fx_ripple(self, i, e):
        mask = geom.region(self.canvas, e, 6)
        box = self.bounds(mask)
        if box is None:
            return self.empty(i, e)
        k, gain, sp = self.mask(mask), e["strength"] / .6, e["speed"]
        if "from" in e:
            wave = f"""vec2 pd=(q-{v2(self.canvas.pt(e['from']))})*vec2(1.,{f(e['flat'])}); float pr=length(pd); float n2=fbm(q*.02+vec2(T*.3,0.)); float ph=pr*.12-T*7.*{f(sp)}+n2*3.; float fade=exp(-pr*.0042);
  vec2 off=pd/max(pr,1.)*sin(ph)*4.*fade; float hl=pow(max(sin(ph+.8),0.),6.)*fade;"""
        else:
            wave = f"""vec2 g=vec2(q.x,q.y*{f(e['flat'])})*.018; float a=fbm(g+vec2(T*.55,T*.8)*{f(sp)}),b=fbm(g*1.9+vec2(-T*.35,T*1.15)*{f(sp)}+4.); vec2 off=vec2(a-.5,b-.5)*13.; float hl=pow(rid(g*2.3+vec2(a,b)*1.6+vec2(0.,T*.9*{f(sp)})),9.)*.6;"""
        self.warp.append(f"if({self.inside(box)}){{ float k=K({k},s)*{self.window(e)}; if(k>.01){{ {wave} s+=off*k*{f(gain)}/S; q=s*S; shine+=hl*k*{f(.22 * gain)}; }} }}")

    def fx_drip(self, i, e):
        c, on = self.canvas, self.window(e)
        size, drop, flat = max(c.dx(e["size"]), 2.2), c.dy(e["fall"]), 3.6
        spots = [c.pt(p) for p in e["points"]]
        gain = .5 + .5 * e["strength"] / .6
        for j, (x, y) in enumerate(spots):
            every = max(e["every"] * (1 + .23 * ((j * 7 + i * 3) % 5) / 5) / e["speed"], .3)
            fall = min(max(.16 * math.sqrt(drop / 60), .12), every * .8)  # 높이 떨어질수록 오래
            swell = every - fall
            r = drop * .35 + size * 9
            box = (x - r * 1.5, y - size * 4, x + r * 1.5, y + drop + r * .6)
            self.color.append(f"""if({self.inside(box)}){{ float cy=T/{f(every)}+{f((j * .37 + i * .19) % 1)},p=fract(cy)*{f(every)}; vec2 a={v2((x, y))}; float gr=clamp(p/{f(swell)},0.,1.),fa=max(p-{f(swell)},0.)/{f(fall)};
  vec2 b=a+vec2(0.,{f(size)}*gr*.9+{f(drop)}*fa*fa); vec2 sz={f(size)}*vec2(mix(.35+.55*gr,.72,step(.001,fa)),mix(.35+.75*gr,1.3,step(.001,fa))); vec2 d=(q-b)/sz; float dl=length(d);
  c=mix(c,pic((q-d*{f(size * 1.7)})/S)*.9+vec3(.8,.9,1.)*exp(-dot(d+vec2(.3,.35),d+vec2(.3,.35))*7.),(1.-smoothstep(.75,1.05,dl))*{on}*{f(min(gain, 1))});
  float ag=p,d2=length((q-a-vec2(0.,{f(drop)}))*vec2(1.,{f(flat)})); float rg=exp(-sq((d2-ag*120.*{f(min(max(size / 5, .6), 1.3))})/7.))*exp(-ag*3.6); if(rg>.01){{ c=mix(c,pic(s+normalize(q-a-vec2(0.,{f(drop)})+.01)*rg*5./S)+vec3(.72,.76,.78)*rg*{f(.34 * gain)},min(rg*3.,1.)*{on}); }} }}""")

    # ---- 김·먼지·빛
    def fx_steam(self, i, e):
        mask = geom.region(self.canvas, e, 46)
        box = self.bounds(mask)
        if box is None:
            return self.empty(i, e)
        k = self.mask(mask)
        self.color.append(f"""if({self.inside(box)}){{ float k=K({k},s)*{self.window(e, .15)}; if(k>.01) for(int i=0;i<2;i++){{ float z=i==0?1.:1.7; vec2 w=vec2(q.x*.0036,q.y*.0028+T*(.30+.12*float(i))*{f(e['speed'])})*z*1.25+float(i)*11.; float fm=fbm(w+.9*vec2(fbm(w*1.5+vec2(0.,T*.2)),fbm(w*1.5+vec2(4.,T*.15))));
  c=mix(c,{v3(e['tint'])},smoothstep(.44,.86,fm)*k*(i==0?{f(min(e['strength'], .95))}:{f(.62 * e['strength'])})); }} }}""")

    def fx_dust(self, i, e):
        k = "1."
        if any(key in e for key in ("polygon", "box", "color")):
            k = f"K({self.mask(geom.region(self.canvas, e, 30))},s)"
        self.air.append(f"""{{ float k={k}*{self.window(e)}; if(k>.01) for(int i=0;i<{int(e['count'])};i++){{float n=float(i)+{f(i * 40)}; vec2 b=vec2(h1(vec2(n,1.3)),h1(vec2(n,7.7))); b+=vec2(.02*sin(T*.7+n),-.025*T*(.4+b.x))*{f(e['speed'])}; b=fract(b); float r=mix(2.5,13.,pow(h1(vec2(n,3.1)),1.6));
  float d=length((uv-b)*S); c+={v3(e['tint'])}*{f(.7 * e['strength'])}*k*(1.-smoothstep(r*.35,r,d))*(.65+.35*sin(T*1.7+n*2.))*mix(1.,.4,r/13.);}} }}""")

    def light_mask(self, e, feather=6):
        path = geom.recipe_path(self.canvas, e["path"]) if "path" in e else None
        return geom.region(self.canvas, e, feather, path)

    def fx_glow(self, i, e):
        mask = self.light_mask(e, 3)
        if mask.max() < .05:
            return self.empty(i, e)
        k = self.mask(mask)
        small = cv2.resize(mask, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
        bloom = cv2.GaussianBlur(small, (0, 0), 5) * .6 + cv2.GaussianBlur(small, (0, 0), 18) * .7
        b = self.mask(np.clip(cv2.resize(bloom, (self.canvas.w, self.canvas.h), interpolation=cv2.INTER_LINEAR), 0, 1))
        sp = e["speed"]
        self.color.append(f"""{{ float k=K({k},s),b=K({b},s); if(k+b>.01){{ float pu=1.+{f(.75 * e['pulse'])}*(.6*sin(T*3.4*{f(sp)})+.4*sin(T*7.9*{f(sp)}+1.)*ns(vec2(T*2.*{f(sp)},3.))); vec3 g={v3(e['tint'])}*{f(e['strength'])}*pu*{self.window(e, .15)};
  c=1.-(1.-min(c,1.))*(1.-clamp(g*(k*(.16+.75*lum(s,1.))+b*.55),0.,.95)); }} }}""")

    def fx_sweep(self, i, e):
        k = "1."
        x0 = y0 = 0.
        x1, y1 = float(self.canvas.w), float(self.canvas.h)
        if any(key in e for key in ("path", "polygon", "box", "color")):
            mask = self.light_mask(e, 6 if "path" in e or "color" in e else 22)
            box = self.bounds(mask)
            if box is None:
                return self.empty(i, e)
            x0, y0, x1, y1 = (float(v) for v in box)
            k = f"K({self.mask(mask)},s)"
        a = math.radians(e["angle"])
        dx, dy = math.cos(a), math.sin(a)
        spots = [x * dx + y * dy for x in (x0, x1) for y in (y0, y1)]
        wide = e["wide"] * self.canvas.w
        lo, hi = min(spots) - wide * 2, max(spots) + wide * 2
        count = round(e["times"])
        self.color.append(f"""{{ float k={k}; if(k>.01){{ float r=clamp((t-{f(e['start'])})/{f(e['end'] - e['start'])},0.,1.); float x=mix({f(lo)},{f(hi)},r>=1.?1.:fract(r*{f(count)})); float b=exp(-sq((dot(q,{v2((dx, dy))})-x)/{f(wide)})); if(b>.004){{
  vec2 px=11./S; vec2 g=vec2(lum(s+vec2(px.x,0),4.)-lum(s-vec2(px.x,0),4.),lum(s+vec2(0,px.y),4.)-lum(s-vec2(0,px.y),4.)); vec3 N=normalize(vec3(-g*8.,1.)); float sp=pow(max(dot(N,normalize(vec3({f(-dx * .5)},{f(-dy * .5)},1.))),0.),20.);
  float l=dot(c,vec3(.33)); c+={v3(e['tint'])}*b*k*{f(e['strength'])}*(.10+l*.55+sp*(.08+l)*.55); }} }} }}""")

    def fx_heat(self, i, e):
        mask = geom.region(self.canvas, e, 40)
        box = self.bounds(mask)
        if box is None:
            return self.empty(i, e)
        sp = 1.6 * e["speed"]
        self.warp.append(f"""if({self.inside(box)}){{ float k=K({self.mask(mask)},s)*{self.window(e, .15)}; if(k>.01){{ s+=(vec2(fbm(vec2(q.x*.02,q.y*.03+T*{f(sp)})),fbm(vec2(q.x*.02+9.,q.y*.03+T*{f(sp)})))-.48)*{f(9 * e['strength'])}*k/S; q=s*S; }} }}""")

    def fx_frost(self, i, e):
        mask = geom.region(self.canvas, e, 8 if "color" in e else 22)
        mask = np.clip(mask * (.55 + .9 * geom.blobs(self.canvas.w, self.canvas.h, 40, 9)) * 1.5 - .25, 0, 1) * (mask > .02)
        box = self.bounds(mask)
        if box is None:
            return self.empty(i, e)
        # 언제 어는지(0=먼저, 1=나중): 점에서 멀수록, 또는 가장자리에서 안쪽으로
        solid = (mask > .3).astype(np.uint8)
        if "from" in e:
            x, y = self.canvas.pt(e["from"])
            yy, xx = np.mgrid[0:self.canvas.h, 0:self.canvas.w].astype("f4")
            order = np.hypot(xx - x, yy - y)
        else:
            # 가장자리에서 조금 먼저 얼되, 네모 테두리가 보이지 않게 군데군데 얼룩으로 번진다
            order = cv2.distanceTransform(cv2.copyMakeBorder(solid, 1, 1, 1, 1, cv2.BORDER_CONSTANT), cv2.DIST_L2, 3)[1:-1, 1:-1]
            order = order / max(float(order.max()), 1) * .35 + geom.blobs(self.canvas.w, self.canvas.h, 130)
        top = float(order[solid > 0].max()) if solid.any() else 1.0
        k, d = self.mask(mask), self.mask(np.clip(order / max(top, 1), 0, 1))
        self.color.append(f"""if({self.inside(box)}){{ float k=K({k},s); if(k>.01){{ float od=K({d},s)*.75+.25*fbm(q*.012); float fr=P({f(e['start'])},{f(e['end'])})*1.25; float g=1.-smoothstep(fr-.22,fr,od); float edge=exp(-sq((od-fr+.10)/.05))*step(.001,fr)*step(fr,1.2);
  vec2 w=q*.016+1.6*vec2(ns(q*.011),ns(q*.011+7.)); float cr=pow(rid(w),5.)*.55+pow(rid(w*2.3+3.),6.)*.55+pow(rid(w*5.1+vec2(1.,8.)),7.)*.5; float l=dot(c,vec3(.33)); vec3 ice=mix(c*vec3(.80,.94,1.08),{v3(e['tint'])}*(.42+.62*l),.55)+{v3(e['tint'])}*cr*.42;
  ice+=vec3(1.)*pow(ns(q*.33),22.)*(.5+.5*sin(T*4.*{f(e['speed'])}+ns(q*.05)*40.))*2.2; c=mix(c,ice+{v3(e['tint'])}*edge*.22,g*k*{f(min(1, .35 + e['strength']))}); }} }}""")

    def fx_leaves(self, i, e):
        if any(key in e for key in ("polygon", "box", "color")):
            mask = geom.region(self.canvas, e, 14)
        else:
            mask = _green(self.canvas.image)
        if mask.max() < .05:
            return self.empty(i, e)
        # 자리 밖(줄기·건물)이 끌려가지 않게 흐려서 가장자리의 움직임을 0으로 보낸다
        k = self.mask(cv2.GaussianBlur(mask, (0, 0), 5))
        sp = e["speed"]
        self.warp.append(f"""{{ float k=K({k},s)*{self.window(e, .15)}; if(k>.01){{ float gust=.55+.75*ns(vec2(T*.5*{f(sp)},q.x*.0012)); s+=k*(vec2(ns(q*.012+vec2(-T*1.2*{f(sp)},0.))-.5,ns(q*.012+vec2(5.,-T*{f(sp)}))-.5)*{f(15 * e['strength'])}*gust+vec2(sin(T*1.5*{f(sp)}+q.y*.004),0.)*{f(3.5 * e['strength'])})/S; q=s*S; }} }}""")

    # ---- 층 벌리기·초점
    def fx_split(self, i, e):
        c = self.canvas
        n, gap = len(e["cuts"]), c.dy(e["gap"]) * (.4 + e["strength"])
        lines = []
        for a, b in e["cuts"]:
            (x0, y0), (x1, y1) = c.pt(a), c.pt(b)
            lines.append((y0 - (y1 - y0) / (x1 - x0) * x0, (y1 - y0) / (x1 - x0)))
        span = e["end"] - e["start"]
        each = span / (1 + (n - 1) * .5 * e["stagger"])
        moves = []
        for j in range(n):
            a = e["start"] + (span - each) * (j / (n - 1) if n > 1 else 0)
            p = f"P({f(a)},{f(a + each)})"
            moves.append(f"{f(gap)}*{'(1.-' + p + ')' if e['close'] else p}")
        self.functions.append(f"""
vec2 splt(vec2 q,out float gp,out float ed,out float ln){{ float G[{n}]=float[{n}]({','.join(moves)}); float A[{n}]=float[{n}]({','.join(f(a) for a, _ in lines)}); float B[{n}]=float[{n}]({','.join(f(b) for _, b in lines)});
  float sum=0.; for(int i=0;i<{n};i++) sum+=G[i]; float y=q.y+sum*.5; gp=0.;ed=0.;ln=0.;
  for(int i=0;i<{n};i++){{ float bb=A[i]+B[i]*q.x+(fbm(vec2(q.x*.02,float(i)*9.))-.5)*22.; float open=smoothstep(0.,40.,G[i]); if(y>bb){{ if(y<bb+G[i]){{gp=smoothstep(0.,14.,G[i]);ed=(y-bb)/max(G[i],1.);ln=0.;return vec2(q.x,bb);}} ln=max(ln,exp(-(y-bb-G[i])*.07)*open); y-=G[i]; }} else ln=max(ln,exp(-(bb-y)*.07)*open); }} return vec2(q.x,y); }}""")
        # 벌어지면 그림 위아래가 화면 밖으로 밀려나므로 늘어진 가장자리가 안 보이게 조금 더 확대한다
        self.zoom = max(self.zoom, 1 + .25 * n * gap / c.h)
        self.warp.append("q=splt(q,gp,ed,ln); s=q/S;")
        self.base = "mix(pic(s),vec3(.05,.045,.045)+vec3(.20,.15,.10)*ed*ed,gp)"
        self.color.insert(0, f"c+={v3(e['tint'])}*ln*(1.-gp)*{f(.27 * e['strength'])};")

    def fx_focus(self, i, e):
        self.need("blur", BLUR)
        c = self.canvas
        raw = self.depth[..., 1]
        spots = []
        for p in (e["from"], e["to"]):
            x, y = c.pt(p)
            gx = int(min(max(x / c.w * raw.shape[1], 0), raw.shape[1] - 1))
            gy = int(min(max(y / c.h * raw.shape[0], 0), raw.shape[0] - 1))
            patch = raw[max(gy - 4, 0):gy + 5, max(gx - 4, 0):gx + 5]
            spots.append((x, y, float(np.median(patch))))
        (x0, y0, d0), (x1, y1, d1) = spots
        # 두 점의 깊이가 비슷하면(단면·평평한 그림) 화면에서 떨어진 거리로 흐린다
        deep = min(abs(d1 - d0) / .25, 1.0)
        self.focus = (f"""float foc=P({f(e['start'])},{f(e['end'])}); vec2 fp=mix({v2((x0, y0))},{v2((x1, y1))},foc); float far={f(deep)}*abs(hd-mix({f(d0)},{f(d1)},foc))*34.+{f(1 - deep)}*max(length(q-fp)-170.,0.)*.030; float br=clamp(far-2.2,0.,15.)*{f(e['strength'] / .6)};""")

    # ---- 오려 옮기기
    def prepare_sprites(self):
        """move·lift: 물체를 오리고 빈자리를 채운 판을 만든다. 여러 효과의 빈자리는 한 번에 채운다."""
        c = self.canvas
        self.cutouts, self.paved, self.ways, self.strips, self.written = {}, {}, {}, {}, {}
        hole = np.zeros((c.h, c.w), np.uint8)
        plate, beyond = c.image, None
        bodies = []  # 모든 move의 (효과 번호, 물체, 알파)
        for i, e in enumerate(self.recipe["effects"]):
            if e["type"] == "move":
                self.cutouts[i] = [np.zeros((c.h, c.w), np.uint8), []]
                path = self.written[i] = geom.travel_path(c, e["path"])
                seen = [{"dir": item["dir"], "bounds": c.box(item["box"])} for item in e["items"]]
                for it in seen:  # 오리기 전이라 상자로 어림한다
                    x0, y0, x1, y1 = it["bounds"]
                    it.update(center=((x0 + x1) / 2, (y0 + y1) / 2), ahead=(y1 - y0) / 2, across=min(x1 - x0, y1 - y0) / 2)
                    it["angle"] = path.at(path.project(*it["center"])[0])[3]
                    self.depart(it, path)
                try:
                    path, self.strips[i], note = roadway.steer(c, path, e, seen)
                except Exception as exc:  # 한 번 난 오류는 다시 그려도 난다: 장면을 버리지 않고 적힌 길로 짧게
                    self.strips[i], note = roadway.BROKEN, _stumble(exc)
                self.ways[i] = path
                if note:
                    self.warnings.append(f"effects[{i}](move): {note}")
                for item in e["items"]:
                    box = c.box(item["box"])
                    a, h = geom.cut_object(c.image, box)
                    if not a.any():
                        self.warnings.append(f"effects[{i}](move): 물체를 못 오림")
                        continue
                    ys, xs = np.where(a)
                    it = {"dir": item["dir"], "center": ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), "bounds": box, "halo": None}
                    # 가는 방향으로 본 물체의 반길이·반너비
                    it["angle"] = path.at(path.project(*it["center"])[0])[3]
                    it["ahead"], it["across"] = (max(float(np.percentile(np.abs(m), 98)), 2.0) for m in
                                                 geom.turn(xs - it["center"][0], ys - it["center"][1], it["angle"]))
                    self.cutouts[i][1].append(it)
                    bodies.append((i, it, a, h))
            elif e["type"] == "lift":
                area = geom.region(c, e, .3)
                solid = (area > .5).astype(np.uint8)
                if solid.any():
                    hole = np.maximum(hole, cv2.dilate(solid, np.ones((7, 7), np.uint8)))
                    self.cutouts[i] = (cv2.GaussianBlur(area, (0, 0), 1.2), None)
        if bodies:
            # 그림자·전조등 빛을 바닥에서 걷어 낸다
            lit, every, roads = plate.astype("f4"), np.maximum.reduce([a for *_, a, _ in bodies]), {}
            for i in sorted({i for i, *_ in bodies}):
                mine, kept = [(it, a, h) for n, it, a, h in bodies if n == i], []
                trust = self.strips[i].trust if self.ways[i] is not self.written[i] else None
                road = roads[i] = geom.Road(c.image, self.ways[i], [it for it, *_ in mine], every, trust)
                for it, a, h in mine:
                    fit = road.trim(c.image, a)
                    if not fit.any():  # 남은 것이 없으면 그 물체만 그대로 둔다
                        self.cutouts[i][1].remove(it)
                        self.warnings.append(f"effects[{i}](move): 물체를 못 오림")
                        continue
                    if fit is not a:
                        h = cv2.dilate((fit > 0).astype(np.uint8), np.ones((7, 7), np.uint8)) | road.scraps
                    ys, xs = np.where(fit)
                    it["bounds"] = (xs.min() - 3, ys.min() - 3, xs.max() + 4, ys.max() + 4)
                    kept.append((it, fit))
                    self.cutouts[i][0] = np.maximum(self.cutouts[i][0], fit)
                    hole = np.maximum(hole, h)
                for group in geom.clusters([it["bounds"] for it, _ in kept]):
                    items = [kept[j][0] for j in group]
                    bare = [kept[j][1] for j in group]
                    try:
                        found = geom.halo(c.image, items, bare, road)
                    except Exception as exc:
                        if not road.traced:
                            raise
                        road.traced = False  # 찾은 길에서만 하는 일을 빼고 예전 방식으로
                        self.warnings.append(f"effects[{i}](move): {_fall_back(exc)}")
                        found = geom.halo(c.image, items, bare, road)
                    if found is None:
                        continue
                    (x0, y0, x1, y1), wipe, carry, deep, ground, may, shares = found
                    part = lit[y0:y1, x0:x1]
                    part += (geom.unlit(part, wipe, ground) - part) * may[..., None]
                    hole[y0:y1, x0:x1] |= deep
                    for it, share in zip(items, shares):
                        u0, v0, u1, v1 = it["bounds"]
                        pad = int(max(u1 - u0, v1 - v0) * 1.1) + 20
                        u0, v0, u1, v1 = max(u0 - pad, x0), max(v0 - pad, y0), min(u1 + pad, x1), min(v1 + pad, y1)
                        cut = np.s_[v0 - y0:v1 - y0, u0 - x0:u1 - x0]
                        it["halo"] = (u0, v0, u1, v1), carry[cut] ** share[cut][..., None]  # 나눠 가진 것을 모두 곱하면 원래 배율
            if not self.flat:
                self.raw = geom.level(self.raw, np.maximum.reduce([self.cutouts[i][0] for i in roads]))
            plate = np.clip(lit, 0, 255).astype(np.uint8)
            self.paved = {i: road.mask(plate, hole) for i, road in roads.items() if road.color is not None}
            known = [road.beyond() for road in roads.values() if road.color is not None]
            for off, (i, road) in zip(known, ((i, road) for i, road in roads.items() if road.color is not None)):
                if road.traced:
                    was = off.copy()
                    try:
                        road.mend(off, plate, hole)
                    except Exception as exc:
                        off[:] = was
                        self.warnings.append(f"effects[{i}](move): {_fall_back(exc)}")
            beyond = np.logical_and.reduce(known) if known else None
            for cut in self.cutouts.values():
                if cut[1] is not None:
                    cut[0] = cv2.GaussianBlur(cut[0], (0, 0), 1.4).astype("f4") / 255
        if hole.any():
            paved = np.maximum.reduce(list(self.paved.values())) if self.paved else None
            self.plate = geom.fill_holes(plate, hole, paved, beyond)
            if self.paved:
                geom.settle(self.plate, c.image, paved, np.logical_or.reduce([roads[i].likely() for i in self.paved]))
            if bodies:
                # 그림에서 찾은 길로 바꾼 것은 그 길이 휜 대로 잇는다. 곧게 이으면 굽은 가장자리 선 곁에 선이 하나 더 생긴다
                found = [i for i in self.paved if self.ways[i] is not self.written[i]]
                for i in list(found):
                    was = self.plate.copy()
                    try:
                        geom.join_along(self.plate, geom.touching(hole, self.cutouts[i][0] > .5), self.paved[i], self.ways[i])
                    except Exception as exc:
                        self.plate = was
                        found.remove(i)  # 아래에서 예전처럼 곧게 잇는다
                        self.warnings.append(f"effects[{i}](move): {_fall_back(exc)}")
                rest = [i for i in self.paved if i not in found]
                if rest or not found:
                    some = np.logical_or.reduce([self.cutouts[i][0] > .5 for i in rest]) if found else None
                    geom.join_lines(self.plate, hole if some is None else geom.touching(hole, some), paved, next((roads[i].way for i in rest), None))

    def halos(self, items, index, paved):
        """물체마다의 그림자·빛 배율을 길 텍스처 한 장에 네 개씩 나눠 담고, 물체를 그리기 전에 바닥에 곱한다.
        paved(도로로 확인된 곳) 밖에는 곱하지 않아, 보도·나무·연석은 차가 지나가도 그대로다."""
        c = self.canvas
        rows, cols = -(-c.h // geom.FIELD_STEP), -(-c.w // geom.FIELD_STEP)
        having = [j for j, it in enumerate(items) if it["halo"]]
        k = self.mask(paved) if having else 0
        grid = 1 if len(having) == 1 else 2
        for start in range(0, len(having), grid * grid):
            layer = np.zeros((rows, cols, 4), "f4")
            for slot, j in enumerate(having[start:start + grid * grid]):
                (x0, y0, x1, y1), ratio = items[j]["halo"]
                th, tw = rows // grid, cols // grid
                ty, tx = slot // grid * th, slot % grid * tw
                tile = cv2.resize(ratio - 1, (tw, th), interpolation=cv2.INTER_AREA)
                tile[[0, -1]] = 0
                tile[:, [0, -1]] = 0
                layer[ty:ty + th, tx:tx + tw, :3] = tile[..., ::-1]
                self.color.append(f"""{{ vec4 A=spA{index}[{j}]; vec2 d=q-spB{index}[{j}].xy,l=vec2(A.x*d.x+A.y*d.y,-A.y*d.x+A.x*d.y),z=(spC{index}[{j}].xy+l-{v2((x0, y0))})/{v2((x1 - x0, y1 - y0))};
  if(z.x>0.&&z.x<1.&&z.y>0.&&z.y<1.) c*=1.+K({k},s)*F({len(self.fields)},({v2((tx + .5, ty + .5))}+z*{v2((tw - 1, th - 1))})/{v2((cols, rows))}).rgb; }}""")
                items[j]["halo"] = True  # 배율은 이제 필요 없다(메모리)
            self.fields.append(layer)

    def sprite(self, mask, items, place, shadow=0.):
        """place(t) → 물체마다 (가운데 x, y, 배율, 회전). 셰이더에는 거꾸로 돌리는 행렬을 넣는다."""
        n, index = len(items), len(self.sprites)
        k = self.mask(mask)
        half = [(max(b[2] - m[0], m[0] - b[0]), max(b[3] - m[1], m[1] - b[1])) for m, b in
                ((it["center"], it["bounds"]) for it in items)]
        self.sprites.append({"name": index, "count": n, "place": place, "items": items, "half": half})
        self.functions.append(f"uniform vec4 spA{index}[{n}],spB{index}[{n}],spC{index}[{n}];")
        shade = ""
        if shadow:
            shade = f"vec2 z=C.xy+(q-B.xy)*A.x-vec2(6.,20.)*{f(shadow)}*A.w; c*=1.-{f(.5 * shadow)}*A.w*K({k + 1},z/S);"
            self.mask(cv2.GaussianBlur(mask, (0, 0), 14))
        self.color.append(f"""for(int i=0;i<{n};i++){{ vec4 A=spA{index}[i],B=spB{index}[i],C=spC{index}[i]; {shade} vec2 d=q-B.xy; vec2 l=vec2(A.x*d.x+A.y*d.y,-A.y*d.x+A.x*d.y); if(abs(l.x)<B.z&&abs(l.y)<B.w){{ vec2 z=(C.xy+l)/S; float a=K({k},z); if(a>.003) c=mix(c,textureLod(img,z,max(lod0,0.)).rgb,a); }} }}""")

    def depart(self, it, path):
        """물체가 장면의 어느 때에 원래 자리를 지나는가(0 처음 ~ 1 끝).
        한가운데 앞에서 지나게 해, 앞뒤로 조금씩만 벗어난다(빈자리·겹침이 덜 보임).
        화면 끝에 잘린 물체는 잘린 쪽이 보이지 않게: 들어오는 것은 끝에, 나가는 것은 처음에 원래 자리에 있다."""
        x0, y0, x1, y1 = it["bounds"]
        a = path.at(path.project(*it["center"])[0])[3]
        out = it["dir"] * (((x1 >= self.canvas.w) - int(x0 <= 0)) * math.cos(a) + ((y1 >= self.canvas.h) - int(y0 <= 0)) * math.sin(a))
        it["pass"] = .35 if abs(out) < .2 else 0. if out > 0 else 1.

    def fx_move(self, i, e):
        mask, items = self.cutouts.get(i, (None, None))
        if not items:
            return self.empty(i, e)
        c = self.canvas

        def trips(path, strip):
            for it in items:
                self.depart(it, path)
            # 멀리 있는(작은) 것부터 그려 가까운 것이 위에 온다
            items.sort(key=lambda it: roadway.near(path, it))
            # 장면 내내 바닥에 닿는 자리가 도로 안인 데까지만 간다
            spans, notes = roadway.leash(strip, path, items, e)
            return [(roadway.ride(path, it, e["turn"]), *span) for it, span in zip(items, spans)], notes
        try:
            rides, notes = trips(self.ways[i], self.strips[i])
        except Exception as exc:
            rides, notes = trips(self.written[i], roadway.BROKEN)[0], [_stumble(exc)]
        self.warnings += [f"effects[{i}](move): {note}" for note in notes]

        def place(t):
            r = min(max((t - e["start"]) / (e["end"] - e["start"]), 0), 1)
            return [(*go(begin + (end - begin) * r), 1.) for go, begin, end in rides]
        for it in items:
            x, y = it["center"]
            if not (0 <= x <= c.w and 0 <= y <= c.h):
                self.warnings.append(f"effects[{i}](move): 잘려 나간 자리의 물체가 있음")
        self.halos(items, len(self.sprites), self.paved.get(i))
        self.sprite(mask, items, place)
        self.sprites[-1]["rides"] = True

    def fx_lift(self, i, e):
        if i not in self.cutouts:
            return self.empty(i, e)
        c = self.canvas
        mask, _ = self.cutouts[i]
        ys, xs = np.where(mask > .02)
        box = (xs.min() - 2, ys.min() - 2, xs.max() + 3, ys.max() + 3)
        center = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        dx, dy, gain = c.dx(e["by"][0]), c.dy(e["by"][1]), .4 + e["strength"]

        def place(t):
            p = cam.ease("inout", (t - e["start"]) / (min(e["end"], 1) - e["start"]))
            float_ = math.sin(t * self.seconds * 1.6 * e["speed"]) * 3 * p  # 들린 뒤에도 살짝 떠 있는 느낌
            return [(center[0] + dx * p * gain, center[1] + dy * p * gain + float_, 1 + (e["scale"] - 1) * p, 0., p)]
        self.sprite(mask, [{"center": center, "bounds": box}], place, e["shadow"])

    def fx_grains(self, i, e):
        c = self.canvas
        path = geom.recipe_path(c, e["path"])
        n = max(4, int(round(e["count"] * (.5 + .5 * e["strength"] / .6))))
        n = min(n, 60)
        base = max(c.dx(e["size"]), 2.5)
        mid = float(np.median(path.o[:, 2]))
        rng = np.random.default_rng(11 + i)
        if "pick" in e:
            x0, y0, x1, y1 = c.box(e["pick"])
        else:
            x0, y0 = path.o[:, 0].min() - mid * .5, path.o[:, 1].min() - mid * .5
            x1, y1 = path.o[:, 0].max() + mid * .5, path.o[:, 1].max() + mid * .5
        x0, x1 = max(x0, 20.), min(max(x1, x0 + 1), c.w - 20.)
        y0, y1 = max(y0, 20.), min(max(y1, y0 + 1), c.h - 20.)
        seed = rng.random((n, 8))
        index = len(self.grains)
        life = np.clip(1.6 / e["speed"], .4, 5) * (.75 + .7 * seed[:, 0])

        def place(t):
            T = t * self.seconds
            cycle = T / life + seed[:, 1] * 3
            p, turn = cycle % 1, np.floor(cycle)
            again = lambda k: (seed[:, k] + turn * (.381 + .113 * k)) % 1  # 되살아날 때마다 다른 자리
            v = (again(2) * 2 - 1) * .85
            near = again(3)
            r = base * (.55 + .95 * near * near)
            # 처음엔 빠르고 끝에서 잦아든다(쌓이는 느낌). 앞으로만 간다
            go = 1 - (1 - p) ** 1.8
            u0 = again(4) * path.length * .55
            u = u0 + go * path.length * (.35 + .1 * again(5))
            x, y, w, a = path.at(u)
            size = np.clip(w / mid, .35, 2.5)
            r = r * size
            hop = e["hop"] * r * 1.8 * np.abs(np.sin(p * 9)) * (1 - p)
            alpha = np.clip(p / .1, 0, 1) * np.clip((1 - p) / .18, 0, 1)
            way = np.where(np.cos(a) >= 0, 1., -1.)
            travel = go * path.length * .4 * w / np.maximum(r, 1)
            A = np.stack([x - np.sin(a) * v * w, y + np.cos(a) * v * w - hop, r, way * np.minimum(travel, 7)], 1)
            B = np.stack([x0 + again(6) * (x1 - x0), y0 + again(7) * (y1 - y0), alpha, again(5)], 1)
            return A.astype("f4"), B.astype("f4")
        self.grains.append({"name": index, "count": n, "place": place})
        top = float(path.o[:, 2].max())
        box = (path.o[:, 0].min() - top - 60, path.o[:, 1].min() - top - 80, path.o[:, 0].max() + top + 60, path.o[:, 1].max() + top + 60)
        cover = f"K({self.mask(geom.region(c, e, 2))},s)" if e.get("behind") else "1."
        self.functions.append(f"uniform vec4 gA{index}[{n}],gB{index}[{n}];")
        self.color.append(f"""if({self.inside(box)}){{ float cv={cover}*{self.window(e)}; for(int i=0;i<{n};i++){{ vec4 A=gA{index}[i],B=gB{index}[i]; vec2 d=q-A.xy; float dl=length(d),R=A.z; if(dl<R*2.2&&B.z>.01){{ float vis=B.z*cv,an=A.w; mat2 ro=mat2(cos(an),-sin(an),sin(an),cos(an)); vec2 l=ro*d; float th=atan(l.y,l.x); float rr=R*(.78+.18*sin(th*3.+B.w*6.)+.09*sin(th*5.+B.w*19.));
  vec2 sd=d-vec2(R*.25,R*.6); c*=1.-.42*exp(-dot(sd,sd)/(R*R*.8))*vis; vec3 cc=pic((B.xy+l)/S); float lt=dot(normalize(vec3(d/R,.7)),normalize(vec3(-.3,-.8,.5))); cc=cc*(.62+.72*max(lt,0.))+.07*pow(max(lt,0.),12.); c=mix(c,cc,(1.-smoothstep(rr-1.4,rr+.6,dl))*vis); }} }} }}""")

    def empty(self, i, e):
        self.warnings.append(f"effects[{i}]({e['type']}): 자리에 해당하는 곳이 그림에 없어 건너뜀")

    # ---- 합치기
    def assemble(self, steps_max):
        camera = self.camera
        if self.flat:
            view = CAM_FLAT
        else:
            # 앞뒤가 화면에서 벌어지는 최대 픽셀만큼만 촘촘히 찾는다(약하면 빠르게)
            pan = max(abs(camera["pan"][0]) * self.canvas.w, abs(camera["pan"][1]) * self.canvas.h) * .4
            spread = (abs(camera["push"]) * .6 * self.canvas.h + pan) * self.recipe["parallax"]
            view = CAM_DEEP % {"steps": int(min(max(spread / 1.3, 12), steps_max))}
        custom = self.recipe.get("custom")
        code = recipes.strip_comments(custom["glsl"]) if custom else ""
        parts = [HEAD.replace(PIC, self.pic_text), view, *self.helpers, *self.functions]
        if custom:
            parts.append("vec3 custom(vec3 c,vec2 s,vec2 q,float T,float t){\n#line 1\n" + code + "\nreturn c;\n}")
        base = self.base
        focus = getattr(self, "focus", "")
        if focus:
            base = f"br>.6?blurred(s,br):({base})"
        body = "\n".join(["void main(){ float T=t*D,gp=0.,ed=0.,ln=0.,shine=0.; vec2 s=cam(),q=s*S; vec3 c;", *self.warp, focus,
                          f"c={base}; c+=vec3(.75,.85,.95)*shine;", *self.color, *self.late,
                          "c=custom(c,s,q,T,t);" if custom else "", *self.air, "o=vec4(clamp(c,0.,4.),1.);}"])
        return "\n".join([*parts, body])

    def frame_values(self, t, hold=None):
        """장면 안 위치 t에서 셰이더에 넣을 값(이름 → 숫자·배열). hold를 주면 카메라만 그 위치에 세워 둔다(효과가 바꾼 것만 재려고)."""
        v = cam.view(self.camera, t if hold is None else hold, self.zoom)
        out = {"t": t, "cz": v["z"], "cB": v["B"], "cf": v["f"], "cC": v["C"], "cmv": v["mv"]}
        for sp in self.sprites:
            A, B, C = [], [], []
            for (x, y, scale, turn, lifted), it, half in zip(sp["place"](t), sp["items"], sp["half"]):
                scale = max(scale, .05)
                A.append((math.cos(turn) / scale, math.sin(turn) / scale, 0., lifted))
                B.append((x, y, *half))
                C.append((*it["center"], 0., 0.))
            for name, rows in (("spA", A), ("spB", B), ("spC", C)):
                out[f"{name}{sp['name']}"] = np.array(rows, "f4")
        for g in self.grains:
            a, b = g["place"](t)
            out[f"gA{g['name']}"], out[f"gB{g['name']}"] = a, b
        return out


def _stumble(exc):
    """도로를 재다 난 오류를 알리는 말."""
    return f"도로를 재다 오류가 나 적힌 길로 짧게 보냄({type(exc).__name__}: {' '.join(str(exc).split())[:80]})"


def _fall_back(exc):
    """차가 떠난 자리를 찾은 길에 맞춰 고치다 난 오류를 알리는 말. 그 일만 빼고 예전 방식으로 그린다."""
    return f"떠난 자리를 고치다 오류가 나 예전 방식으로 메움({type(exc).__name__}: {' '.join(str(exc).split())[:80]})"


def _green(image):
    """초록 잎만(회색·하늘은 빼고)."""
    f_ = cv2.GaussianBlur(image, (0, 0), 3).astype("f4") / 255
    return geom.smooth(.015, .09, f_[..., 1] - np.maximum(f_[..., 0], f_[..., 2]))
