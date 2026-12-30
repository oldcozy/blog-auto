"""블록 장면 설명의 형식과 검사기. 표준 라이브러리만 쓴다(2단계에서 백엔드가 똑같은 파일을 쓸 수 있게).

    clean = normalize(scene)                  # 틀리면 SceneError(.problems: 고칠 점 목록, Claude에게 그대로 돌려줄 수 있다)
    clean, problems, warnings = check(scene)
    scene_hash(clean)                         # 같은 설명·초면 다시 그리지 않아도 된다
    describe()                                # Claude 지시문에 넣을 설명(이 파일의 표에서 만들어 어긋나지 않는다)

사람이 말하듯 적는다: 누가(who) 무엇을(do) 어디로(to)·무엇을(what) 언제(start~end). 시각은 장면 길이의 비율 0~1.
거리·걸음 수·관절·카메라 거리는 적지 않는다. 엔진이 셈한다(play.py·shots.py).
"""

import difflib
import hashlib
import json
import math
import re

VERSION = 2  # 새로 쓰는 설명의 판. 2부터 카메라의 size·height를 비우면 엔진이 고르고, 여럿을 모아 세우고, 물건을 다뤄도 얼굴을 보이고, 면·김을 새 모양으로 그린다
VERSIONS = (1, 2)  # 옛 설명(1)은 처음 그린 때와 같은 구도와 모양으로 그린다
BLOCKS = "6"  # 블록 엔진 번호. 프로그램이 앱에 알리고, 그림이 눈에 띄게 달라지거나 옛 프로그램이 모르는 것이 생기면 올린다(해시에 들어간다)
FIRST = "3"  # 1판 설명의 해시에 쓰는 번호: 그림이 그대로라 이미 그려 둔 것을 다시 그리지 않게 한다
SECOND = "4"  # 2판 설명의 해시에 쓰는 번호. 뒤에 생긴 행동·인물·세트·물건(SINCE)을 쓴 설명만 그것이 생긴 번호를 쓴다
SINCE = {"strike": "5", **dict.fromkeys(("rabbit", "moon", "ladder", "mortar", "pestle", "rice_cake", "doorbell", "pound", "climb", "steady"), "6")}
SECONDS = (0.3, 20.0)
MAX_THINGS, MAX_CAST, MAX_ACTS, MAX_SHOTS, MAX_PARTS, MAX_MOVES = 24, 5, 40, 4, 60, 8

COLORS = ("white", "cream", "beige", "sand", "brown", "dark brown", "black", "gray", "light gray", "dark gray", "silver", "gold", "red", "orange", "yellow",
          "green", "dark green", "mint", "teal", "sky", "blue", "navy", "purple", "lavender", "pink", "coral")
SETS = {"room": "거실(나무 바닥, 벽, 창)", "yard": "마당(잔디, 울타리, 나무)", "street": "길거리(찻길, 보도, 건물)", "field": "들판(풀밭, 언덕, 나무)",
        "shop": "가게(타일 바닥, 진열장)", "rooftop": "옥상(난간, 물탱크, 실외기, 빨랫줄, 뒤로 도시)", "hallway": "아파트 복도(문 여럿, 계량기, 우산, 창밖)", "bathroom": "욕실(타일, 세면대, 욕조, 샤워기)",
        "kitchen": "부엌(싱크대, 가스레인지, 찬장, 냉장고)", "office": "사무실(책상, 모니터, 의자)", "meeting": "회의실(긴 탁자, 의자 줄, 칠판)", "elevator": "엘리베이터 안(좁다. 둘셋까지)", "alley": "골목(벽돌 빌라, 전봇대)", "moon": "달 위(잿빛 땅과 구덩이, 둥근 지평선, 검은 하늘의 별과 작은 지구. door를 두면 달 위의 작은 집이 함께 선다)", "studio": "배경 없는 한 색 바탕(물건·원리를 보일 때)"}
TIMES = {"day": "낮", "evening": "저녁(노을)", "night": "밤"}
MOONS = {"big": "하늘에 크게 뜬 보름달(yard·street·field·rooftop·alley의 밤이나 저녁)", "roof": "5층 빌라 옥상에 6층처럼 얹힌 큰 달과 옥상에서 달까지 이은 사다리(alley·street의 밤)"}
MOONLIT = {"big": ("yard", "street", "field", "rooftop", "alley"), "roof": ("alley", "street")}
TONES = {"warm": "따뜻하게", "clear": "맑게", "cool": "서늘하게", "pink": "분홍빛"}
SPOTS = ("center", "left", "right", "front", "back", "front left", "front right", "back left", "back right")
SIDES = ("front", "back", "left", "right")
FILLS = ("none", "kibble", "water", "milk", "rice", "soup", "coffee", "ramen", "broth", "noodles", "kimchi")
FILL_ALIASES = {"food": "kibble", "empty": "none", "ramyeon": "ramen", "ramyun": "ramen", "noodle": "noodles"}
TOPPINGS = {"egg": "달걀", "scallion": "파", "kimchi": "김치", "noodle_block": "마른 면 덩어리"}

# 물건: 설명, 기본 빛깔(color·accent), 특징. on=위에 놓을 수 있음, seat=앉을 수 있음, in=안에 담음, small=물거나 들 수 있음, wall=벽에 붙음, flow=스스로 흐르고 일렁임
THINGS = {
    "sofa": ("소파", "teal", "cream", "on seat"), "chair": ("의자", "brown", "cream", "on seat"), "bench": ("긴 의자", "brown", "dark gray", "on seat"),
    "bed": ("침대", "sky", "white", "on seat"), "table": ("탁자", "brown", "brown", "on"), "low_table": ("낮은 탁자", "sand", "brown", "on"),
    "counter": ("계산대·조리대", "cream", "brown", "on"), "shelf": ("선반장", "brown", "cream", "on"), "fridge": ("냉장고", "mint", "silver", ""),
    "lamp": ("키 큰 전등", "cream", "brown", ""), "tv": ("텔레비전", "dark gray", "brown", ""), "plant": ("화분", "coral", "green", ""),
    "rug": ("깔개", "yellow", "coral", "flat"), "cushion": ("방석·쿠션", "coral", "yellow", "flat"), "pet_bed": ("반려동물 침대", "lavender", "cream", "flat"),
    "door": ("문", "brown", "gold", "wall"), "window": ("창", "white", "sky", "wall"), "picture": ("액자", "brown", "sky", "wall"),
    "bowl": ("밥그릇·그릇", "silver", "silver", "in small"), "plate": ("접시", "white", "sky", "on small"), "cup": ("컵", "coral", "coral", "in small"),
    "pot": ("냄비", "red", "dark gray", "in small"), "bottle": ("병", "green", "white", "small"), "can": ("깡통", "red", "silver", "small"),
    "box": ("상자", "sand", "beige", "on in small"), "bag": ("봉지·자루", "coral", "cream", "small"), "basket": ("바구니", "sand", "brown", "in small"),
    "gift": ("선물 상자", "red", "yellow", "small"), "kibble": ("사료 한 입", "brown", "brown", "small"), "bone": ("뼈다귀", "cream", "cream", "small"),
    "bread": ("빵", "sand", "beige", "small"), "apple": ("사과", "red", "green", "small"), "fish": ("생선", "sky", "blue", "small"), "cake": ("케이크", "cream", "pink", "small"),
    "ball": ("공", "red", "white", "small"), "book": ("책", "blue", "white", "small"), "phone": ("휴대폰", "dark gray", "sky", "small"),
    "letter": ("편지·종이", "white", "red", "small"), "coin": ("동전", "gold", "gold", "small"), "clock": ("시계", "white", "red", "small"),
    "tree": ("나무", "green", "brown", ""), "pine": ("뾰족한 나무", "dark green", "brown", ""), "bush": ("덤불", "green", "green", ""), "flower": ("꽃", "pink", "yellow", ""),
    "rock": ("돌", "gray", "gray", "on"), "fence": ("울타리", "white", "white", ""), "house": ("집", "cream", "coral", ""), "dog_house": ("개집", "coral", "cream", ""),
    "car": ("차", "blue", "light gray", ""), "street_lamp": ("가로등", "dark gray", "yellow", ""), "sign": ("세운 간판(글자 없음)", "yellow", "brown", ""),
    "mailbox": ("우체통", "red", "dark gray", ""),
    "boat": ("배. 위에 서거나 앉아 함께 움직인다", "brown", "cream", "on"),
    "sink": ("싱크대", "mint", "silver", "on"), "stove": ("가스레인지", "cream", "dark gray", "on"), "cupboard": ("찬장", "mint", "silver", "wall"), "washbasin": ("세면대와 거울", "white", "silver", "on"),
    "bathtub": ("욕조", "white", "silver", "on in"), "shower": ("벽 샤워기", "silver", "gray", "wall"), "towel": ("걸린 수건", "coral", "white", "wall"), "mat": ("발판·매트", "teal", "cream", "flat"),
    "office_desk": ("모니터 놓인 사무 책상", "sand", "dark gray", "on"), "office_chair": ("사무 의자", "teal", "dark gray", "on seat"), "long_table": ("긴 회의 탁자", "brown", "dark gray", "on"), "copier": ("복사기", "white", "dark gray", ""), "board": ("흰 칠판", "white", "red", "wall"),
    "water_tank": ("옥상 물탱크", "yellow", "dark gray", "on in"), "outdoor_unit": ("에어컨 실외기", "white", "dark gray", "on"), "clothesline": ("빨래 널린 빨랫줄", "white", "coral", ""), "utility_pole": ("전봇대", "gray", "dark gray", ""), "meter": ("계량기", "light gray", "gray", "wall"),
    "umbrella": ("접은 우산", "blue", "brown", "small"), "bucket": ("양동이", "sky", "silver", "in small"), "bin": ("쓰레기통", "gray", "white", ""),
    "noodle_block": ("마른 라면 면 덩어리", "yellow", "sand", "small"), "ramen_bag": ("라면 봉지", "red", "yellow", "small"), "soup_packet": ("스프 봉지", "silver", "red", "small"), "noodle_pile": ("수북이 쌓인 익은 면 더미. moves의 grow로 부푼다", "yellow", "sand", "small"), "kimchi_box": ("김치통", "white", "red", "on small"),
    "chopsticks": ("젓가락", "brown", "brown", "small"),
    "broom": ("빗자루", "brown", "yellow", "small"), "stick": ("긴 막대", "brown", "brown", "small"), "back_scratcher": ("효자손", "sand", "brown", "small"), "ladle": ("국자", "silver", "dark gray", "small"), "spatula": ("뒤집개", "silver", "dark gray", "small"),
    "mortar": ("절구. 하얀 떡 반죽이 담겨 있다", "sand", "white", "in"), "pestle": ("절굿공이", "sand", "brown", "small"), "rice_cake": ("하얀 떡", "white", "light gray", "small"),
    "ladder": ("이어 붙인 아주 긴 사다리. 바닥에 서서 화면 위로 끝없이 올라간다(밖에서만)", "sand", "red", ""), "doorbell": ("초인종. at을 {\"by\":문}으로 하면 문 옆에 붙는다", "white", "orange", "wall"),
    "stream": ("물줄기. at에서 to까지 자라며 흐름", "sky", "white", "flow"), "smoke": ("연기·김. 피어오름", "light gray", "white", "flow"), "fire": ("불. 일렁임", "orange", "yellow", "flow"),
    "build": ("목록에 없는 것을 parts로 직접 지음", "sand", "sand", "on small")}
ALIASES = {"food_bowl": "bowl", "pet_bowl": "bowl", "dish": "plate", "mug": "cup", "couch": "sofa", "carpet": "rug", "pillow": "cushion", "desk": "table", "food": "kibble",
           "coffee_table": "low_table", "stone": "rock", "vase": "plant", "jar": "bottle", "streetlight": "street_lamp", "ship": "boat", "raft": "boat", "water": "stream", "steam": "smoke", "flame": "fire",
           "kitchen_sink": "sink", "gas_stove": "stove", "tub": "bathtub", "bath": "bathtub", "tank": "water_tank", "washstand": "washbasin", "whiteboard": "board", "trash": "bin", "trash_can": "bin", "noodles": "noodle_block", "monitor": "office_desk", "pail": "bucket", "doormat": "mat",
           "broomstick": "broom", "mop": "broom", "pole": "stick", "rod": "stick", "backscratcher": "back_scratcher", "scratcher": "back_scratcher", "scoop": "ladle", "turner": "spatula", "usu": "mortar", "muller": "pestle", "mallet": "pestle", "tteok": "rice_cake", "dough": "rice_cake", "mochi": "rice_cake", "bell": "doorbell", "door_bell": "doorbell", "long_ladder": "ladder"}
SHAPES = {"box": "둥근 상자", "ball": "공·타원", "rod": "기둥(top으로 위쪽 굵기 비율, 0이면 고깔)", "tub": "위가 열린 그릇(top으로 위쪽 굵기 비율)"}
FINISHES = ("matte", "wood", "metal", "fur", "glow")
HOLDS = ("bottom", "top", "left", "right", "front", "back", "center")
PACES = {"soft": "천천히 떠나 천천히 멈춤", "even": "같은 빠르기", "fall": "점점 빨라져 떨어지고 살짝 튐"}
SWAYS = {"float": "물에 뜬 듯 오르내리며 기우뚱. set.flood가 있으면 차오르는 물을 타고 함께 오른다", "wobble": "젤리·면처럼 출렁출렁", "shake": "덜덜 떨림"}

BEASTS, PEOPLE = ("dog", "cat"), ("adult", "child", "rabbit")  # 네 발, 두 발
CAST = {"dog": "강아지", "cat": "고양이", "adult": "어른", "child": "아이", "rabbit": "토끼(두 발로 서서 손을 쓰고, 사람이 하는 행동을 모두 한다)"}
CAST_ALIASES = {"puppy": "dog", "kitten": "cat", "person": "adult", "man": "adult", "woman": "adult", "mom": "adult", "dad": "adult", "kid": "child", "boy": "child", "girl": "child", "bunny": "rabbit", "hare": "rabbit"}
LOOKS = {  # 생김새: 이름 → (기본값, 고를 수 있는 것, 설명). 고를 것이 "color"면 빛깔, None이면 참거짓
    "beast": {"color": ("orange", "color", "털"), "belly": ("cream", "color", "배·주둥이"), "socks": ("cream", "color", "발"),
              "ears": ("", ("floppy", "pointed"), "귀 처짐·쫑긋"), "pattern": ("none", ("none", "patch", "stripes"), "얼룩·줄무늬"), "collar": ("", "color", "목걸이(인식표가 달림)")},
    "person": {"top": ("yellow", "color", "윗옷"), "bottom": ("blue", "color", "바지"), "shoes": ("white", "color", "신"), "skin": ("#f1c7a0", "color", "살갗"),
               "hair": ("short", ("short", "long", "bun", "tails", "cap", "none", "perm", "chignon"), "머리 모양. perm은 뽀글 파마, chignon은 쪽진 머리"), "hair_color": ("dark brown", "color", "머리색"), "cap": ("red", "color", "모자(hair가 cap일 때)"),
               "apron": ("", "color", "앞치마"), "sleeves": ("long", ("long", "short"), "소매"), "glasses": (False, None, "안경"),
               "old": (False, None, "노인: 주름·흰 눈썹·굽은 등. 머리도 light gray나 white로"), "beard": ("none", ("none", "mustache", "goatee", "full"), "콧수염·턱수염·덥수룩"), "beard_color": ("", "color", "수염색. 없으면 머리색"),
               "brows": ("", "color", "눈썹색. 없으면 머리색"), "outfit": ("plain", ("plain", "suit", "pajamas"), "정장(깃·넥타이. 빛깔은 top·bottom)·잠옷"), "tie": ("red", "color", "넥타이"),
               "helmet": ("", "color", "안전모"), "badge": (False, None, "목에 건 사원증")},
    "rabbit": {"color": ("white", "color", "털"), "ears": ("up", ("up", "bent"), "귀 쫑긋·한쪽이 접힘"), "top": ("", "color", "조끼"), "apron": ("", "color", "앞치마"), "headband": ("", "color", "머리띠"), "glasses": (False, None, "안경")}}
LATER = ("old", "beard", "beard_color", "brows", "outfit", "tie", "helmet", "badge")  # 나중에 더한 생김새: 적은 것만 넣는다(옛 설명의 꼴과 해시가 그대로이게)
MOODS = {"calm": "담담함", "serious": "진지함", "worry": "걱정", "surprise": "놀람", "sleepy": "졸림", "smile": "웃음", "angry": "화남"}
POSES = {"stand": "서기", "sit": "앉기", "lie": "엎드리기·눕기", "sleep": "잠자기"}

# 행동: who(b=네 발, p=사람), 꼭 있어야 하는 것(need), 써도 되는 것(may), 몸을 다 쓰는 일인가(body: 앞의 일이 끝나야 시작), 끝을 안 적으면 걸리는 초
ACTS = {
    "walk": ("걸어감. 너무 멀면 저절로 뛴다", "bp", ("to",), ("via", "face"), True, None), "run": ("뛰어감", "bp", ("to",), ("via", "face"), True, None),
    "turn": ("제자리에서 to 쪽으로 몸을 돌림", "bp", ("to",), (), True, 0.7), "stand": ("일어섬·멈춰 섬", "bp", (), (), True, 0.7),
    "sit": ("앉음. on이 있으면 그 위에(바로 앞까지 먼저 walk)", "bp", (), ("on",), True, 0.8), "lie": ("엎드림(사람은 누움). on도 됨", "bp", (), ("on",), True, 1.0),
    "sleep": ("엎드려 눈을 감고 잠", "bp", (), ("on",), True, 1.2),
    "eat": ("그릇의 것이나 손·입에 든 것을 먹음", "bp", ("what",), (), True, None), "grab": ("동물은 입으로 물고 사람은 손으로 듦. 그 뒤로 계속 들고 다님", "bp", ("what",), (), True, 0.9),
    "drop": ("든 것을 내려놓음. to가 없으면 바로 앞 바닥", "bp", (), ("what", "to"), True, 0.8),
    "pour": ("든 것(what)을 to 위로 들어 기울여 부음. 물줄기가 든 것의 입에서 나와 to 안으로 떨어지고 to가 차오른다. fill은 붓는 것(안 적으면 든 것에 맞게), makes는 다 부은 뒤 to에 담긴 것(안 적으면 저절로)", "p", ("to",), ("what", "fill", "makes"), True, 2.4),
    "add": ("든 것(what)을 to 안에 넣음. 라면 봉지·면·스프·김치처럼 섞이는 것은 안으로 들어가 사라지고 to에 담긴 것이 바뀐다. makes는 넣은 뒤 to에 담긴 것(안 적으면 저절로)", "bp", ("to",), ("what", "makes"), True, 1.6),
    "stack": ("든 것(what)을 to 위의 더미에 얹음. to는 물건이나 바닥의 자리. 여럿이 같은 to에 저마다 얹으면 빈 다음 자리에 차곡차곡 쌓인다", "p", ("to",), ("what",), True, 1.6),
    "knock": ("to(문)를 두드림. to가 초인종(doorbell)이면 손끝으로 누름. answer에 사람을 적으면 그 사람은 문 뒤에 있다가(자리는 엔진이 정함) 문이 열리고 걸어 나온다", "p", ("to",), ("answer",), True, 3.0),
    "pound": ("절굿공이(what)를 두 손으로 들어 to(절구) 안의 떡 반죽을 쿵쿵 찧음. 끝이 반죽에 닿고 반죽이 눌리는 것은 엔진이 맞춘다. times는 찧는 횟수(안 적으면 시간에 맞게)", "p", ("to",), ("what", "times"), True, None),
    "climb": ("to(사다리)를 두 손과 두 발로 한 칸씩 올라감. 여럿이 같은 사다리를 오르면 줄지어 오른다(먼저 적은 사람이 위). start가 0이면 이미 오르는 중이다. 그 뒤로는 사다리에 남는다", "p", ("to",), (), True, None),
    "steady": ("to(사다리) 곁에 서서 두 손으로 붙잡아 줌", "p", ("to",), (), True, None),
    "strike": ("든 것(what)의 끝으로 to를 쿵쿵 침. to는 ceiling(천장)·wall(벽)·floor(바닥). 닿는 자리·천장 높이·디딤대·먼지는 엔진이 맞춘다. times는 치는 횟수(안 적으면 시간에 맞게)", "p", ("to",), ("what", "times"), True, None),
    "give": ("든 것을 to에게 건넴", "bp", ("to",), ("what",), True, 1.2),
    "reach": ("to 쪽으로 손(앞발)을 뻗음", "bp", ("to",), (), False, None), "pet": ("to를 쓰다듬음", "p", ("to",), (), False, None),
    "wave": ("손을 흔듦", "p", (), (), False, None), "look": ("to를 바라봄. 다음 look까지 이어짐", "bp", ("to",), (), False, None),
    "tilt": ("고개를 갸웃", "bp", (), (), False, None), "nod": ("고개를 끄덕임", "bp", (), (), False, None), "shake": ("고개를 저음", "bp", (), (), False, None),
    "talk": ("입을 움직여 말함(짖음)", "bp", (), (), False, None), "wag": ("꼬리를 흔듦", "b", (), (), False, None),
    "feel": ("mood의 표정을 지음: " + " · ".join(f"{k}({v})" for k, v in MOODS.items()) + ". 안 적으면 담담한 얼굴이고, end가 없으면 다음 feel까지 말하거나 걷는 동안에도 남는다", "bp", ("mood",), (), False, None),
    "surprise": ("깜짝 놀람: 눈이 커지고 움찔", "bp", (), ("to",), False, 1.2), "joy": ("기뻐함: 웃는 눈, 들썩임", "bp", (), (), False, None),
    "wary": ("눈치를 봄: 몸을 낮추고 귀를 눕힘", "bp", (), (), False, None)}
ACT_ALIASES = {"stop": "stand", "pick": "grab", "pick_up": "grab", "bite": "grab", "hold": "grab", "lift": "grab", "put": "drop", "put_down": "drop", "go": "walk", "look_at": "look",
               "put_in": "add", "insert": "add", "pour_into": "pour", "pile": "stack", "pile_up": "stack", "knock_on": "knock", **dict.fromkeys(("press", "push", "ring", "ring_bell", "press_bell", "ring_doorbell", "press_doorbell"), "knock"), "climb_up": "climb", "go_up": "climb", "hold_ladder": "steady", "support": "steady", "happy": "joy", "drink": "eat", "hand": "give", "bark": "talk", "mood": "feel", "face": "feel", "expression": "feel",
               **dict.fromkeys(("hit", "bang", "bang_on", "poke", "tap", "thump", "beat", "bump", "prod", "smack", "whack", "hammer", "hit_with"), "strike")}
SURFACES = {"ceiling": "천장", "wall": "벽", "floor": "바닥"}  # strike로 치는 면
STRUCK = (*SURFACES, "left wall", "right wall")
SURFACE_ALIASES = {"roof": "ceiling", "ceil": "ceiling", "the ceiling": "ceiling", "ground": "floor", "the floor": "floor", "the wall": "wall", "side wall": "wall"}
STRIKES_MOST = 12
CEILED = ("room", "shop", "hallway", "bathroom", "kitchen", "office", "meeting", "elevator")  # 천장과 옆벽이 있는 곳
HANDLES = ("pour", "add", "stack", "strike", "pound")  # 들고 하는 일. 들지 않았으면 처음부터 들고 있던 것으로 본다(grab을 따로 적지 않아도 된다)
POURS = {"bottle": "water", "can": "coffee", "bowl": "water", "cup": "water", "pot": "water", "bucket": "water", "basket": "kibble", "box": "kibble", "bag": "kibble", "ramen_bag": "noodles", "soup_packet": "broth", "kimchi_box": "kimchi"}  # 부을 수 있는 것과 안 적었을 때 나오는 것
MIXES = {"ramen_bag": "noodles", "noodle_block": "noodles", "noodle_pile": "noodles", "soup_packet": "broth", "kimchi_box": "kimchi", "kibble": "kibble"}  # add로 넣으면 섞여 사라지는 것과 그것이 보태는 것
WETS = ("sink", "washbasin", "plant", "flower", "bush", "build")  # 담는 그릇은 아니지만 부어도 되는 것
MOOD_ALIASES = {"neutral": "calm", "happy": "smile", "worried": "worry", "sad": "worry", "surprised": "surprise", "tired": "sleepy", "mad": "angry", "anger": "angry"}
SIZES = {"all": "모두 보이게", "full": "온몸", "knee": "무릎 위", "face": "얼굴", "detail": "물건·손·입 아주 가까이"}
FROMS = ("auto", "front", "front left", "front right", "left", "right")
HEIGHTS = {"low": "바닥 가까이", "eye": "눈높이", "high": "조금 위", "top": "거의 위에서"}
MOVES = {"still": "멈춤", "follow": "따라감", "in": "다가감", "out": "물러남", "orbit": "옆으로 돎"}
NAME = re.compile(r"[a-z][a-z0-9_]{0,23}")


class SceneError(ValueError):
    def __init__(self, problems):
        self.problems = list(problems)
        super().__init__(" / ".join(self.problems))


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e9  # 자릿수가 아주 큰 정수는 실수로 바뀌지 않는다


def trouble(exc):
    """예상 못 한 오류를 고칠 점 한 줄로(앱과 Claude에게 가는 말)."""
    return f"이 장면은 몸짓으로 풀지 못했어요({type(exc).__name__}: {str(exc)[:120]}). 행동을 더 단순하게 나누거나 물건의 자리를 바꿔 주세요"


def looks_of(kind):
    return LOOKS["beast" if kind in BEASTS else kind if kind in LOOKS else "person"]


def engine(scene):
    """이 설명의 해시에 쓰는 엔진 번호. 새것(SINCE)을 쓰지 않는 설명은 그림이 그대로라 예전 번호를 지킨다."""
    scene = scene if isinstance(scene, dict) else {}
    setting = scene.get("set") if isinstance(scene.get("set"), dict) else {}
    used = [setting.get("kind"), "moon" if setting.get("moon") else None]
    for key, name in (("things", "kind"), ("cast", "kind"), ("acts", "do")):
        used += [row.get(name) for row in scene.get(key) or [] if isinstance(row, dict)]
    base = FIRST if scene.get("version") == 1 else SECOND
    return max([base, *(SINCE[v] for v in used if isinstance(v, str) and v in SINCE)], key=int)


def surface(value):
    """치는 면의 이름(천장·벽·바닥). 아니면 None."""
    value = named(value)
    text = value.strip().lower().replace("_", " ").replace("-", " ") if isinstance(value, str) else ""
    text = SURFACE_ALIASES.get(text, text)
    return text if text in STRUCK else None


def named(value):
    """to에 적힌 이름: 이름만 적었거나 {"in"|"on"|"by":이름}. 자리([x, z])면 None."""
    value = next((value[k] for k in ("in", "on", "by") if k in value), None) if isinstance(value, dict) else value
    return value if isinstance(value, str) else None


def features(thing):
    return THINGS[thing["kind"]][3].split()


class _Check:
    def __init__(self):
        self.problems, self.warnings, self.ids, self.kinds, self.version, self.where, self.moon = [], [], {}, {}, VERSION, "room", ""

    def bad(self, where, text):
        self.problems.append(f"{where}: {text}")

    def note(self, where, text):
        self.warnings.append(f"{where}: {text}")

    def pick(self, where, value, options, default=None, aliases=None):
        """목록에서 하나. 비슷한 이름이 있으면 알려 준다."""
        if value is None and default is not None:
            return default
        text = value.strip().lower() if isinstance(value, str) else value
        text = (aliases or {}).get(text, text) if isinstance(text, str) else text
        if isinstance(text, str) and text in options:
            return text
        near = difflib.get_close_matches(str(text), [str(o) for o in options], 1, .6)
        self.bad(where, f"'{str(value)[:30]}'은(는) 없어요." + (f" '{near[0]}'인가요?" if near else "") + f" 쓸 수 있는 것: {', '.join(str(o) for o in options)}")
        return default if default is not None else next(iter(options))

    def number(self, where, value, lo, hi, default):
        if value is None:
            return default
        if not _num(value):
            self.bad(where, f"숫자여야 해요({lo}~{hi})")
            return default
        if not lo <= value <= hi:
            self.note(where, f"{value} → {min(max(value, lo), hi)}(범위 {lo}~{hi})")
        return round(min(max(float(value), lo), hi), 4)

    def color(self, where, value, default):
        if value is None or value == "":
            return default
        text = str(value).strip().lower().replace("grey", "gray")
        if text in COLORS or re.fullmatch(r"#[0-9a-f]{6}", text):
            return text
        near = difflib.get_close_matches(text, COLORS, 1, .6)
        self.bad(where, f"모르는 빛깔 '{text[:20]}'." + (f" '{near[0]}'인가요?" if near else "") + ' "#rrggbb"나 이름으로 적어 주세요: ' + ", ".join(COLORS))
        return default

    def extra(self, where, value, known):
        more = sorted(str(k)[:20] for k in value if k not in known)
        if more:
            self.note(where, f"모르는 값은 쓰지 않아요({', '.join(more)})")

    def rows(self, where, value, most, spare=0):
        """목록의 줄들. spare는 앱이 저절로 더하는 것의 자리(알리는 한도에는 넣지 않는다)."""
        if value is None:
            return []
        if isinstance(value, dict):
            value = [value]
        if not isinstance(value, list):
            self.bad(where, "목록이어야 해요")
            return []
        if len(value) > most + spare:
            self.bad(where, f"{len(value)}개예요. {most}개까지예요")
        out = []
        for i, row in enumerate(value[:most + spare]):
            if isinstance(row, dict):
                out.append((f"{where}[{i}]", row))
            else:
                self.bad(f"{where}[{i}]", "{...} 꼴이어야 해요")
        return out

    def ref(self, where, value, me=None, want=None, text=""):
        """이름 하나. want: 물건·인물이 갖춰야 할 특징."""
        if not isinstance(value, str) or value not in self.ids:
            near = difflib.get_close_matches(str(value), list(self.ids), 1, .5)
            self.bad(where, f"'{str(value)[:24]}'라는 이름이 things·cast에 없어요." + (f" '{near[0]}'인가요?" if near else f" 있는 이름: {', '.join(self.ids) or '없음'}"))
            return None
        if value == me:
            self.bad(where, "자기 자신은 쓸 수 없어요")
            return None
        if want and want not in self.ids[value].split():
            good = [name for name, has in self.ids.items() if want in has.split()]
            self.bad(where, f"'{value}'{text}" + (f" 되는 것: {', '.join(good)}" if good else ""))
            return None
        return value

    def place(self, where, value, me=None, words=SPOTS):
        """자리: 이름난 칸 · [x, z] · {"by"} · {"on"} · {"in"} · 이름만 적으면 그것의 곁."""
        if isinstance(value, str):
            text = value.strip().lower().replace("_", " ").replace("-", " ")
            text = {"left back": "back left", "right back": "back right", "left front": "front left", "right front": "front right", "middle": "center"}.get(text, text)
            if text in words:
                return text
            if value in self.ids:
                return {"by": value} if self.ref(where, value, me) else None
            self.bad(where, f"모르는 자리 '{value[:30]}'. {', '.join(words)}, things·cast의 이름, " + '{"by":이름,"side":"left"}, {"on":이름}, {"in":이름}, [x,z] 가운데 하나로 적어 주세요')
            return None
        if isinstance(value, (list, tuple)):
            if len(value) == 2 and all(_num(v) for v in value):
                return [self.number(where, v, -6, 6, 0.0) for v in value]
            self.bad(where, "[x, z] 두 숫자여야 해요(m. x는 오른쪽, z는 화면 앞쪽이 더하기)")
            return None
        if isinstance(value, dict):
            keys = [k for k in ("by", "on", "in") if k in value]
            if len(keys) == 1:
                key = keys[0]
                name = self.ref(f"{where}.{key}", value[key], me, {"by": None, "on": "on|flat", "in": "in"}[key] if key != "on" else None)
                flow = me and "flow" in self.ids.get(me, "").split()  # 물줄기·연기·불은 무엇의 위에서나(사람 머리에서도) 난다
                if name and key == "on" and not flow and not {"on", "flat"} & set(self.ids[name].split()):
                    self.bad(f"{where}.on", f"'{name}' 위에는 올릴 수 없어요")
                    name = None
                if name and key == "in" and "in" not in self.ids[name].split():
                    name = None
                if not name:
                    return None
                out = {key: name}
                if value.get("side") is not None:
                    out["side"] = self.pick(f"{where}.side", value["side"], SIDES)
                if key == "by" and value.get("gap") is not None:
                    out["gap"] = self.number(f"{where}.gap", value["gap"], 0, 3, 0.1)
                self.extra(where, value, (key, "side", "gap"))
                return out
        self.bad(where, '자리를 "back left" · 이름 · {"by":이름} · {"on":이름} · {"in":이름} · [x,z] 가운데 하나로 적어 주세요')
        return None

    def face(self, where, value, me):
        """바라보는 쪽: 화면의 앞뒤왼오 또는 이름."""
        if value is None:
            return None
        if value in SIDES:
            return value
        return self.ref(where, value, me)

    def name(self, where, value, kind):
        text = value if value is not None else kind
        if not isinstance(text, str) or not NAME.fullmatch(text) or text in SPOTS or text in SIDES:
            self.bad(f"{where}.id", "영어 소문자·숫자·_로 된 이름이어야 해요(예: bowl, dog2). left·front 같은 자리 이름은 쓸 수 없어요")
            text = f"{kind}{len(self.ids)}"
        if text in self.ids:
            self.bad(f"{where}.id", f"'{text}'가 두 번 나와요. 다르게 이름 지어 주세요")
        return text

    # ---- 부분마다
    def setting(self, value):
        if value is None:
            value = {}
        if isinstance(value, str):
            value = {"kind": value}
        if not isinstance(value, dict):
            self.bad("set", '{"kind":"room", ...} 꼴이어야 해요')
            value = {}
        self.extra("set", value, ("kind", "time", "tone", "wall", "floor", "decor", "flood", "moon"))
        flood = self.flood(value["flood"]) if value.get("flood") is not None else None
        decor = value.get("decor", True)
        if not isinstance(decor, bool):
            self.bad("set.decor", "true나 false여야 해요")
        out = {"kind": self.pick("set.kind", value.get("kind"), SETS, "room", {"none": "studio", "living_room": "room", "house": "room", "garden": "yard", "road": "street", "store": "shop", "roof": "rooftop", "corridor": "hallway", "toilet": "bathroom", "meeting_room": "meeting", "lift": "elevator", "lunar": "moon", "moon_surface": "moon", "on_the_moon": "moon"}),
                "time": self.pick("set.time", value.get("time"), TIMES, "day", {"sunset": "evening", "morning": "day"}), "tone": self.pick("set.tone", value.get("tone"), TONES, "warm"),
                "wall": self.color("set.wall", value.get("wall"), ""), "floor": self.color("set.floor", value.get("floor"), ""), "decor": decor is not False,
                **({"flood": flood} if flood else {})}
        if out["kind"] == "moon":  # 달의 하늘은 늘 검다
            out["time"] = "night"
        return {**out, **self.moonlight(value.get("moon"), out, value.get("time"))}

    def moonlight(self, value, out, time):
        """밤하늘의 큰 달. 적은 것만 돌려준다(옛 설명의 꼴과 해시가 그대로이게)."""
        if value in (None, False, "", "none", "small"):
            return {}
        how = self.pick("set.moon", "big" if value is True else value, MOONS, None, {"full": "big", "large": "big", "huge": "big", "sky": "big", "on_roof": "roof", "rooftop": "roof", "on_the_roof": "roof"})
        if out["kind"] not in MOONLIT[how]:
            where = ", ".join(MOONLIT[how])
            if how == "roof":
                self.bad("set.moon", f"빌라 옥상에 얹힌 달은 set의 kind가 {where}일 때만 보여요")
            else:
                self.note("set.moon", f"{out['kind']}에서는 하늘의 큰 달이 보이지 않아 뺐어요. 보이는 곳: {where}")
            return {}
        self.moon = how
        if out["time"] == "day" or how == "roof" and out["time"] != "night":
            if time is not None:
                self.note("set.moon", "큰 달이 뜬 장면이라 밤으로 그려요")
            out["time"] = "night"
        return {"time": out["time"], "moon": how}

    def three(self, where, value, lo, hi, text):
        """숫자 셋. 아니면 고칠 점을 남기고 None."""
        if not (isinstance(value, (list, tuple)) and len(value) == 3 and all(_num(n) for n in value)):
            self.bad(where, text + " 세 숫자여야 해요")
            return None
        return [self.number(where, n, lo, hi, 0) for n in value]

    def span(self, where, value):
        """[언제부터, 언제까지]."""
        if not (isinstance(value, (list, tuple)) and len(value) == 2 and all(_num(n) for n in value)):
            self.bad(where, "[언제부터, 언제까지] 두 숫자여야 해요(0~1)")
            return None
        out = [self.number(where, n, 0, 1, 0) for n in value]
        if out[1] <= out[0]:
            self.bad(where, f"끝({out[1]})이 처음({out[0]})보다 뒤여야 해요")
        return out

    def change(self, where, row, name=None):
        """시간에 따라 바뀌는 것: moves·sway·show. 적은 것만 돌려준다(옛 설명의 꼴과 해시가 그대로이게). name이 있으면 물건, 없으면 build의 조각."""
        out = {}
        if row.get("moves") is not None:
            moves = [self.step(at, one, name) for at, one in self.rows(f"{where}.moves", row["moves"], MAX_MOVES)]
            moves = sorted((m for m in moves if m), key=lambda m: m["start"])
            if moves:
                out["moves"] = moves
        sway = row.get("sway")
        if sway is not None and sway is not False:
            sway = {"how": sway} if isinstance(sway, str) else sway
            if not isinstance(sway, dict):
                self.bad(f"{where}.sway", f'{"|".join(SWAYS)} 가운데 하나이거나 {{"how":"float","size":0.5}} 꼴이어야 해요')
            else:
                self.extra(f"{where}.sway", sway, ("how", "size"))
                out["sway"] = {"how": self.pick(f"{where}.sway.how", sway.get("how"), SWAYS, None, {"wave": "wobble", "bob": "float", "tremble": "shake"}), "size": self.number(f"{where}.sway.size", sway.get("size"), 0, 1, .5)}
        if row.get("show") is not None:
            span = self.span(f"{where}.show", row["show"])
            if span:
                out["show"] = span
        return out

    def step(self, where, row, name):
        """moves의 한 줄: start~end 동안 처음 모습에서 얼마나 옮기고·커지고·도는가."""
        self.extra(where, row, ("start", "end", "to", "shift", "grow", "turn", "hold", "pace"))
        out = {"start": self.number(f"{where}.start", row.get("start"), 0, 1, 0.0), "end": self.number(f"{where}.end", row.get("end"), 0, 1, 1.0)}
        if out["end"] <= out["start"]:
            self.bad(where, f"end({out['end']})가 start({out['start']})보다 뒤여야 해요")
        if row.get("to") is not None and row.get("shift") is not None:
            self.bad(where, "to와 shift는 하나만 적어 주세요(to는 가서 놓일 자리, shift는 처음 자리에서 옮길 만큼)")
        elif row.get("to") is not None and name is None:
            self.bad(where, "build의 조각에는 to를 쓸 수 없어요. shift로 [오른쪽, 위, 앞] m를 적어 주세요")
        elif row.get("to") is not None:
            out["to"] = self.place(f"{where}.to", row["to"], name)
        elif row.get("shift") is not None:
            out["shift"] = self.three(f"{where}.shift", row["shift"], -12, 12, "[오른쪽, 위, 앞] m(처음 자리에서)")
        if row.get("grow") is not None:
            grow = [row["grow"]] * 3 if _num(row["grow"]) else row["grow"]
            out["grow"] = self.three(f"{where}.grow", grow, 0, 20, "처음 크기의 몇 배인지 숫자 하나이거나 [너비, 높이, 깊이]")
            out["hold"] = self.pick(f"{where}.hold", row.get("hold"), HOLDS, "bottom")
        if row.get("turn") is not None:
            turn = [0, row["turn"], 0] if _num(row["turn"]) else row["turn"]
            out["turn"] = self.three(f"{where}.turn", turn, -1080, 1080, "[x, y, z] 도")
        if not {"to", "shift", "grow", "turn"} & set(out):
            self.bad(where, "to·shift(옮김)·grow(커짐)·turn(돎) 가운데 하나는 있어야 해요")
            return None
        out["pace"] = self.pick(f"{where}.pace", row.get("pace"), PACES, "soft", {"linear": "even", "drop": "fall", "smooth": "soft"})
        return out

    def flood(self, value):
        """세트를 채우는 물: 높이까지 차오르거나 빠진다."""
        if _num(value):
            value = {"height": value}
        if not isinstance(value, dict):
            self.bad("set.flood", '{"height":0.8, "start":0.1, "end":0.9, "color":"sky"} 꼴이어야 해요')
            return None
        self.extra("set.flood", value, ("height", "from", "start", "end", "color", "waves"))
        if value.get("height") is None:
            self.bad("set.flood", "height(물 높이 m)가 있어야 해요. 발목 0.1, 어른 무릎 0.35, 허리 0.65, 가슴 0.9")
        out = {"height": self.number("set.flood.height", value.get("height"), 0, 2.5, .5), "from": self.number("set.flood.from", value.get("from"), 0, 2.5, 0.0),
               "start": self.number("set.flood.start", value.get("start"), 0, 1, 0.0), "end": self.number("set.flood.end", value.get("end"), 0, 1, 1.0),
               "color": self.color("set.flood.color", value.get("color"), "sky"), "waves": self.number("set.flood.waves", value.get("waves"), 0, 1, .4)}
        if out["end"] <= out["start"]:
            self.bad("set.flood", f"end({out['end']})가 start({out['start']})보다 뒤여야 해요")
        return out

    def thing(self, where, row, name):
        kind = self.kinds[name]
        _, color, accent, has = THINGS[kind]
        out = {"id": name, "kind": kind, "at": self.place(f"{where}.at", row.get("at", "center"), name) or "center", "face": self.face(f"{where}.face", row.get("face"), name),
               "size": self.number(f"{where}.size", row.get("size"), .3, 3, 1.0), "color": self.color(f"{where}.color", row.get("color"), color),
               "accent": self.color(f"{where}.accent", row.get("accent"), accent)}
        known = ("id", "kind", "at", "face", "size", "color", "accent")
        if "in" in has.split():
            known += ("fill",)
            out["fill"] = self.pick(f"{where}.fill", row.get("fill"), FILLS, "none", FILL_ALIASES)
            if row.get("topping") is not None:
                known += ("topping",)
                rows = [row["topping"]] if isinstance(row["topping"], str) else row["topping"]
                if isinstance(rows, list):
                    out["topping"] = list(dict.fromkeys(self.pick(f"{where}.topping", v, TOPPINGS, None, {"green_onion": "scallion", "noodles": "noodle_block"}) for v in rows[:8] if v != "none"))
                else:
                    self.bad(f"{where}.topping", f'["egg","scallion"] 꼴의 목록이어야 해요. 쓸 수 있는 것: {", ".join(TOPPINGS)}')
        if kind == "chopsticks":
            known += ("fill",)
            out["fill"] = self.pick(f"{where}.fill", row.get("fill"), ("none", "noodles"), "none", {**FILL_ALIASES, "ramen": "noodles"})
        if kind == "door":
            known += ("open",)
            out["open"] = self.number(f"{where}.open", row.get("open"), 0, 1, 0.0)
        if kind == "build":
            known += ("parts",)
            out["parts"] = self.parts(f"{where}.parts", row.get("parts"))
        if row.get("lift") is not None:
            out["lift"] = self.number(f"{where}.lift", row["lift"], 0, 6, 0.0)
        flow = "flow" in has.split()
        if kind == "stream":
            known += ("to", "arc")
            if row.get("to") is not None:
                out["to"] = self.place(f"{where}.to", row["to"], name)
            if row.get("arc") is not None:
                out["arc"] = self.number(f"{where}.arc", row["arc"], 0, 3, .3)
        known += ("lift", "moves", "sway", "show")
        if flow and row.get("sway") is not None:
            self.note(where, f"{kind}은(는) 스스로 일렁여서 sway를 쓰지 않아요")
        out.update(self.change(where, {**row, "sway": None} if flow else row, name))
        if "wall" in has.split() and any("to" in m for m in out.get("moves", [])):
            self.bad(f"{where}.moves", "벽에 붙은 것은 to로 옮길 수 없어요. shift를 써 주세요")
        self.extra(where, row, known)
        return out

    def parts(self, where, value):
        out = []
        rows = self.rows(where, value, MAX_PARTS)
        if not rows:
            self.bad(where, 'build에는 조각이 하나는 있어야 해요. 예: [{"shape":"box","size":[0.4,0.1,0.3],"at":[0,0.05,0],"color":"red"}]')
        for at, row in rows:
            self.extra(at, row, ("shape", "size", "at", "color", "round", "turn", "top", "finish", "moves", "sway", "show"))
            three = {}
            for key, lo, hi, default in (("size", .005, 6, None), ("at", -6, 6, [0, 0, 0]), ("turn", -180, 180, [0, 0, 0])):
                v = row.get(key, default)
                if not (isinstance(v, (list, tuple)) and len(v) == 3 and all(_num(n) for n in v)):
                    self.bad(f"{at}.{key}", {"size": "[너비(좌우), 높이, 깊이(앞뒤)] m", "at": "[오른쪽, 높이, 앞] m(조각 가운데)", "turn": "[x, y, z] 도"}[key] + " 세 숫자여야 해요")
                    v = default or [.1, .1, .1]
                three[key] = [self.number(f"{at}.{key}", n, lo, hi, 0) for n in v]
            out.append({"shape": self.pick(f"{at}.shape", row.get("shape"), SHAPES, "box"), **three, "color": self.color(f"{at}.color", row.get("color"), "sand"),
                        "round": self.number(f"{at}.round", row.get("round"), 0, 1, .3), "top": self.number(f"{at}.top", row.get("top"), 0, 3, 1.0),
                        "finish": self.pick(f"{at}.finish", row.get("finish"), FINISHES, "matte"), **self.change(at, row)})
        return out

    def actor(self, where, row, name):
        kind = self.kinds[name]
        looks = looks_of(kind)
        out = {"id": name, "kind": kind, "at": self.place(f"{where}.at", row.get("at", "center"), name) or "center", "face": self.face(f"{where}.face", row.get("face"), name),
               "pose": self.pick(f"{where}.pose", row.get("pose"), POSES, "stand"), "size": self.number(f"{where}.size", row.get("size"), .5, 1.6, 1.0)}
        for key, (default, options, _) in looks.items():
            value = row.get(key)
            if key in LATER and value in (None, ""):
                continue
            if options == "color":
                out[key] = self.color(f"{where}.{key}", value, default if key != "socks" else out["belly"])
            elif options is None:
                out[key] = bool(value) if value is not None else default
            else:
                out[key] = self.pick(f"{where}.{key}", value, options, default or ("floppy" if kind == "dog" else "pointed"))
        self.extra(where, row, ("id", "kind", "at", "face", "pose", "size", *looks))
        return out

    def act(self, where, row, cast):
        row = self.striking(row)
        who = self.ref(f"{where}.who", row.get("who"))
        if who and who not in cast:
            self.bad(f"{where}.who", f"'{who}'는 물건이에요. cast의 인물만 움직일 수 있어요")
            who = None
        do = self.pick(f"{where}.do", row.get("do"), ACTS, None, ACT_ALIASES)
        text, able, need, may, _, _ = ACTS[do]
        if not who or str(row.get("do")).strip().lower() not in {*ACTS, *ACT_ALIASES}:
            return None
        where = f"{where}({do})"
        if ("b" if self.kinds[who] in BEASTS else "p") not in able:
            self.bad(where, f"{CAST[self.kinds[who]]}는 할 수 없어요({text})")
        out = {"who": who, "do": do}
        for key in (*need, *may):
            value = row.get(key)
            if value is None:
                if key in need:
                    self.bad(where, f"{key}가 있어야 해요({text})")
                continue
            if key == "what":
                out[key] = self.ref(f"{where}.what", value, who, None)
                if out[key] in cast:
                    self.bad(f"{where}.what", f"'{out[key]}'는 인물이에요. 물건의 이름을 적어 주세요" + ("(쓰다듬으려면 pet)" if do == "grab" else ""))
                elif out[key] and do != "eat" and "small" not in self.ids[out[key]].split():
                    self.bad(f"{where}.what", f"'{out[key]}'은(는) 물거나 들 수 없어요. 작은 물건만 돼요")
            elif key == "on":
                out[key] = (self.place(f"{where}.on", {"on": value["on"], "side": value.get("side")} if isinstance(value, dict) and "on" in value else {"on": value}, who) or {}).get("on")
            elif key == "via":
                spots = value if isinstance(value, list) and not (len(value) == 2 and all(_num(v) for v in value)) else [value]
                out[key] = [p for p in (self.place(f"{where}.via[{i}]", v, who) for i, v in enumerate(spots[:4])) if p]
            elif key == "face":
                out[key] = self.face(f"{where}.face", value, who)
            elif key == "mood":
                out[key] = self.pick(f"{where}.mood", value, MOODS, None, MOOD_ALIASES)
            elif key in ("fill", "makes"):
                out[key] = self.pick(f"{where}.{key}", value, FILLS[1:], None, FILL_ALIASES)
            elif key == "answer":
                out[key] = self.ref(f"{where}.answer", value, who)
                if out[key] and (out[key] not in cast or self.kinds[out[key]] in BEASTS):
                    self.bad(f"{where}.answer", f"'{out[key]}'는 문을 열고 나올 수 없어요. cast의 사람을 적어 주세요")
            elif key == "times":
                out[key] = int(round(self.number(f"{where}.times", value, 1, STRIKES_MOST, 3)))
            elif do in ("climb", "steady", "pound"):
                out[key] = self.aid(f"{where}.to", do, named(value) or value, who)
            elif do == "strike":
                out[key] = self.struck(f"{where}.to", value)
            elif do in ("pour", "add", "knock") or do == "stack" and named(value) in self.ids:
                out[key] = self.target(f"{where}.to", do, named(value) or value, who)
            elif do == "give":
                out[key] = self.ref(f"{where}.to", value, who)
                if out[key] and out[key] not in cast:
                    self.bad(f"{where}.to", f"'{out[key]}'는 물건이에요. 물건에 놓으려면 drop에 to를 적어 주세요")
            elif do == "pet":
                out[key] = self.ref(f"{where}.to", next((value[k] for k in ("by", "on", "in") if k in value), None) if isinstance(value, dict) else value, who)
            else:
                out[key] = self.place(f"{where}.to", value, who, (*SPOTS, "camera", *(("moon",) if self.moon and "moon" not in self.ids else ())) if do in ("look", "turn") else SPOTS)
        out["start"] = self.number(f"{where}.start", row.get("start"), 0, 1, 0.0)
        out["end"] = self.number(f"{where}.end", row.get("end"), 0, 1, None)
        if out["end"] is not None and out["end"] <= out["start"]:
            self.bad(where, f"end({out['end']})가 start({out['start']})보다 뒤여야 해요")
        self.extra(where, row, ("who", "do", *need, *may, "start", "end"))
        return out

    def striking(self, row):
        """치기를 다른 말로 적은 것을 strike로: knock의 to가 천장·벽·바닥이거나, 행동 이름에 면이 들어 있다(hit_ceiling, knock_on_floor)."""
        do = row.get("do").strip().lower().replace(" ", "_").replace("-", "_") if isinstance(row.get("do"), str) else ""
        verb, _, last = do.rpartition("_")
        said = ACT_ALIASES.get(do, do)
        if said in ("pound", "strike"):  # 절구를 치는 것은 찧기, 그 밖의 pound는 치기다
            mortars = [name for name, kind in self.kinds.items() if kind == "mortar"]
            if self.kinds.get(named(row.get("to"))) == "mortar" or do == "pound" and row.get("to") is None and len(mortars) == 1:
                return {**row, "do": "pound", "to": named(row.get("to")) or mortars[0]}
            if do == "pound" and (surface(row.get("to")) or not mortars and self.kinds.get(named(row.get("what"))) != "pestle"):
                return {**row, "do": "strike"}
        verb = verb.removesuffix("_the").removesuffix("_on").removesuffix("_at")
        if last in SURFACES and ACT_ALIASES.get(verb, verb) in ("strike", "knock", "pound"):
            return {**row, "do": "strike", "to": row["to"] if surface(row.get("to")) else last}
        if ACT_ALIASES.get(do, do) == "knock" and surface(row.get("to")) and named(row["to"]) not in self.ids:
            return {**row, "do": "strike"}
        return row

    def struck(self, where, value):
        """칠 면. 물건이나 자리를 적었으면 무엇을 적어야 하는지 알려 준다."""
        face, name = surface(value), named(value)
        if face is None:
            self.bad(where, "칠 수 있는 곳의 이름은 ceiling(천장)·wall(벽)·floor(바닥)예요" + (f". '{name}'은(는) 문이라 do를 knock으로 적어 주세요" if self.kinds.get(name) == "door" else ". 천장을 물건으로 짓지 말고 이 이름을 적어 주세요"))
        elif face != "floor" and self.where not in CEILED:
            self.bad(where, f"{self.where}에는 {'천장' if face == 'ceiling' else '칠 벽'}이 없어요. set의 kind를 {', '.join(CEILED)} 가운데 하나로 하거나 floor(바닥)를 쳐 주세요")
        return face

    def aid(self, where, do, value, who):
        """오르거나 붙잡을 사다리, 찧을 절구 하나."""
        want, text = ("mortar", "절구") if do == "pound" else ("ladder", "사다리")
        name = self.ref(where, value, who)
        if name is not None and self.kinds[name] != want:
            self.bad(where, f"'{name}'은(는) {text}가 아니에요. things에 kind가 {want}인 것을 두고 그 이름을 적어 주세요")
            return None
        return name

    def target(self, where, do, value, who):
        """붓고 넣고 얹고 두드릴 물건 하나."""
        name = self.ref(where, value, who)
        if name is None:
            return None
        has, kind = self.ids[name].split(), self.kinds[name]
        if kind in CAST:
            self.bad(where, f"'{name}'은(는) 인물이에요. 물건을 적어 주세요" + (". 사람에게 쏟아지는 물은 stream으로 적어 주세요" if do == "pour" else ""))
        elif do == "knock" and kind not in ("door", "doorbell"):
            self.bad(where, f"'{name}'은(는) 문이 아니에요. things에 kind가 door인 것을 두고 그 이름을 적어 주세요. 천장·벽·바닥을 치는 것이면 {{\"do\":\"strike\",\"what\":든 것,\"to\":\"ceiling\"}}으로 적어 주세요")
        elif do in ("pour", "add") and "in" not in has and not (do == "pour" and kind in WETS):
            good = [n for n, h in self.ids.items() if "in" in h.split()]
            self.bad(where, f"'{name}'에는 담을 수 없어요." + (f" 되는 것: {', '.join(good)}" if good else " 그릇·컵·냄비·양동이·물탱크 같은 것을 적어 주세요"))
        elif do == "stack" and not {"on", "flat", "small"} & set(has):
            self.bad(where, f"'{name}' 위에는 쌓을 수 없어요. 탁자나 바닥의 자리를 적어 주세요")
        else:
            return name
        return None

    def shot(self, where, row):
        look = row.get("look")
        names = [look] if isinstance(look, str) else look
        if look is None or not isinstance(names, list) or not names:
            names = [name for name in self.ids if self.kinds[name] in CAST] or list(self.ids)
            if look is not None:
                self.bad(f"{where}.look", '찍을 것의 이름이나 이름 목록이어야 해요(예: "dog", ["dog","mom"])')
        sky = [n for n in names if self.moon and n == "moon" and n not in self.ids] or (["moon"] if self.moon and not names else [])  # 큰 달은 이름 moon으로 찍는다
        names = sky + [n for n in (self.ref(f"{where}.look", n) for n in names[:5] if n not in sky) if n]
        self.extra(where, row, ("start", "look", "size", "from", "height", "move"))
        free = self.version > 1  # 2판부터 안 적은 크기·높이는 엔진이 장면을 보고 고른다
        return {"start": self.number(f"{where}.start", row.get("start"), 0, 1, 0.0), "look": names, **({"whole": look is None} if free else {}),
                "size": self.pick(f"{where}.size", row.get("size"), (*SIZES, "auto") if free else SIZES, "auto" if free else "all" if len(names) > 1 else "full"),
                "from": self.pick(f"{where}.from", (row.get("from") or "auto").replace("_", " ").replace("-", " ") if isinstance(row.get("from") or "auto", str) else row["from"], FROMS, "auto"),
                "height": self.pick(f"{where}.height", row.get("height"), (*HEIGHTS, "auto") if free else HEIGHTS, "auto" if free else "eye"), "move": self.pick(f"{where}.move", row.get("move"), MOVES, "in")}

    def aims(self, acts, things, names):
        """찍을 것을 적지 않은 컷에서 인물과 함께 담을 것: 이야기의 눈길이 가는 작은 물건(보거나 손대는 것, 스스로 움직이는 것)."""
        if not any(self.kinds.get(n) in CAST for n in names):
            return []
        aimed = [named(a.get("to")) for a in acts if a["do"] in ("look", "reach", "surprise", "wary")] + [t["id"] for t in things if t.get("moves")]
        return [n for n in dict.fromkeys(aimed) if n in self.kinds and n not in names and {"small", "flow"} & set(self.ids[n].split())][:2]

    def held(self, acts, cast):
        """무엇을 들고 있는지 차례로 따라가 본다: 안 든 것을 내려놓거나, 남이 든 것을 집는 실수를 여기서 잡는다."""
        hands, taken = {name: None for name in cast}, {}
        order = sorted(enumerate(acts), key=lambda p: (p[1]["start"], p[0]))
        for turn, (_, act) in enumerate(order):
            who, do, what = act["who"], act["do"], act.get("what")
            where = f"acts[{act['n']}]({do})"
            done = [a for _, a in order[:turn]]
            if ACTS[do][4] and any(a["who"] == who and a["do"] == "climb" for a in done):
                self.bad(where, f"{who}는 사다리 위에 있어 할 수 없어요. 사다리 위에서는 talk·look·feel·surprise 같은 것만 적고, 내려온 뒤의 일은 다음 장면으로 나눠 주세요")
            elif do == "grab" and what:
                if hands[who] and hands[who] != what:
                    self.bad(where, f"{who}는 이미 '{hands[who]}'을(를) 들고 있어요. 먼저 drop이나 give를 넣어 주세요")
                elif taken.get(what) not in (None, who):
                    self.bad(where, f"'{what}'은(는) {taken[what]}가 들고 있어요")
                else:
                    hands[who], taken[what] = what, who
            elif do in HANDLES:
                pestles = [name for name, kind in self.kinds.items() if kind == "pestle"]
                if do == "pound" and what is None and hands[who] is None and len(pestles) == 1:  # 절굿공이가 하나뿐이면 그것으로 찧는다
                    act["what"] = what = pestles[0]
                if hands[who] is None and what and not taken.get(what) and not any(a.get("what") == what or a["who"] == who and a["do"] in ("grab", "drop", "give", *HANDLES) for a in done):
                    hands[who], taken[what] = what, who  # 집는 것을 적지 않았으면 처음부터 들고 있었다
                if hands[who] is None or what not in (None, hands[who]):
                    self.bad(where, f"{who}가 {'들고 있는 것이 없어요' if hands[who] is None else f'든 것은 {hands[who]}예요'}. what에 들고 있는 것을 적거나 먼저 grab을 넣어 주세요")
                    continue
                act["what"] = what = hands[who]
                if do == "pound" and self.kinds[what] != "pestle":
                    self.bad(where, f"'{what}'(으)로는 찧을 수 없어요. things에 kind가 pestle(절굿공이)인 것을 두고 what에 적어 주세요")
                if what == act.get("to"):
                    self.bad(where, f"'{what}'을(를) 그 자신에게 {'부을' if do == 'pour' else '넣거나 얹을'} 수 없어요. to에 받는 것을 적어 주세요")
                elif do == "pour" and self.kinds[what] not in (*POURS, "build"):
                    self.bad(where, f"'{what}'은(는) 부을 수 없어요. 안에 넣는 것이면 add를 써 주세요")
                if do in ("add", "stack"):
                    hands[who], taken[what] = None, None
            elif do in ("climb", "steady"):
                if hands[who]:
                    self.bad(where, f"사다리에는 두 손이 다 필요해요. {who}가 든 '{hands[who]}'을(를) 먼저 drop으로 내려놓게 해 주세요")
            elif do in ("drop", "give"):
                if hands[who] is None or what not in (None, hands[who]):
                    self.bad(where, f"{who}가 {'들고 있는 것이 없어요' if hands[who] is None else f'든 것은 {hands[who]}예요'}. 먼저 grab을 넣어 주세요")
                    continue
                act["what"] = hands[who]
                taken[hands[who]] = None
                if do == "give" and act.get("to"):
                    if hands[act["to"]]:
                        self.bad(where, f"{act['to']}가 이미 '{hands[act['to']]}'을(를) 들고 있어요")
                    hands[act["to"]] = hands[who]
                    taken[hands[who]] = act["to"]
                hands[who] = None


    def rung(self, out, acts):
        """사다리와 초인종으로 할 수 없는 일."""
        doors = [t["id"] for t in out["things"] if t["kind"] == "door"]
        for act in acts:
            where = f"acts[{act['n']}]({act['do']})"
            if act["do"] == "climb" and self.where == "moon":
                self.bad(where, "달 위에는 사다리의 윗끝만 보여 오를 수 없어요. 오르는 장면은 rooftop 같은 땅의 밤에서 set.moon을 big으로 해 주세요")
            elif act["do"] == "knock" and act.get("answer") and self.kinds.get(act.get("to")) == "doorbell" and not doors:
                self.bad(where, "나올 사람이 있으면 문이 있어야 해요. things에 kind가 door인 것을 두고 초인종의 at을 {\"by\":그 문}으로 적어 주세요")

    def advise(self, out, acts):
        """돌려 적은 붓기·넣기·두드리기·쌓기에 행동 하나로 적는 길을 알려 준다."""
        kinds, people = self.kinds, [a["id"] for a in out["cast"] if a["kind"] in PEOPLE]
        poured = {a["to"] for a in acts if a["do"] == "pour" and a.get("to")}
        for i, thing in enumerate(out["things"]):
            to, at = named(thing.get("to")), thing["at"]
            tap = isinstance(at, dict) and kinds.get(at.get("on")) in ("sink", "washbasin", "shower", *CAST)
            if thing["kind"] == "stream" and people and not tap and to in kinds and to not in poured and "in" in self.ids[to].split():
                self.note(f"things[{i}]", f"사람이 '{to}'에 붓는 것이면 물줄기 '{thing['id']}'을(를) 따로 두지 말고 {{\"who\":\"{people[0]}\",\"do\":\"pour\",\"what\":든 것,\"to\":\"{to}\"}}로 적어 주세요. 물줄기와 차오르는 것은 엔진이 그려요")
        self.slabs(out, acts, people)
        dropped = {}
        for act in acts:
            to, where = act.get("to"), f"acts[{act['n']}]({act['do']})"
            name = named(to)
            if act["do"] == "drop" and isinstance(to, dict) and "in" in to and kinds.get(act.get("what")) in MIXES:
                self.note(where, f"'{act['what']}'을(를) '{name}'에 넣는 것이면 do를 add로 적어 주세요. 안으로 들어가고 담긴 것이 바뀌어요")
            elif act["do"] == "drop" and act.get("what"):
                dropped.setdefault(json.dumps(name if name in kinds else to), []).append((where, act))
            elif act["do"] in ("reach", "pet") and kinds.get(name) == "door":
                self.note(where, f"문을 두드리는 것이면 {{\"do\":\"knock\",\"to\":\"{name}\",\"answer\":나올 사람}}으로 적어 주세요. 두드리는 손과 열리는 문, 나오는 사람을 엔진이 그려요")
        for rows in dropped.values():
            if len({a["who"] for _, a in rows}) > 1 and len({kinds[a["what"]] for _, a in rows}) == 1:
                self.note(rows[-1][0], "여럿이 같은 것을 한곳에 모으는 것이면 do를 stack으로, to를 모두 같은 물건이나 자리로 적어 주세요. 빈 다음 자리에 차곡차곡 쌓여요")

    def slabs(self, out, acts, people):
        """천장을 판으로 흉내 낸 것에 strike로 적는 길을 알려 준다. 판의 끝과 도구의 끝은 아무도 맞추지 않아 떠 보인다."""
        tools = {t["id"] for t in out["things"] if t["kind"] in ("broom", "stick", "back_scratcher", "ladle", "spatula", "umbrella", "build")}
        busy = any(a["do"] in ("strike", "reach") or a["do"] == "grab" and a.get("what") in tools for a in acts)
        for i, thing in enumerate(out["things"]):
            called = re.search(r"ceil|roof|cheonjang", thing["id"]) and thing["kind"] in ("build", "box", "table", "low_table", "long_table", "mat", "rug", "shelf")
            size, lift = thing["size"], thing.get("lift", 0)
            flat = busy and any(p["shape"] == "box" and min(p["size"][0], p["size"][2]) * size >= .5 and max(p["size"][0], p["size"][2]) * size >= .9 and p["size"][1] * size <= .35 and p["at"][1] * size + lift >= 1.25 for p in thing.get("parts", []))
            if called or flat:
                who = people[0] if people else "사람"
                self.note(f"things[{i}]", f"천장을 '{thing['id']}' 같은 판으로 흉내 내지 말고 빼 주세요. 방에는 천장이 있고, 치는 것은 {{\"who\":\"{who}\",\"do\":\"strike\",\"what\":든 것,\"to\":\"ceiling\"}} 하나로 적으면 도구의 끝이 천장에 닿게 엔진이 맞춰요")


def check(scene):
    """(정리한 설명 또는 None, 고칠 점, 알림). 무엇이 들어와도 예외를 내지 않는다."""
    try:
        return _check(scene)
    except Exception as exc:
        return None, [f"장면 설명을 읽지 못했어요({type(exc).__name__}: {str(exc)[:120]})"], []


def _check(scene):
    c = _Check()
    if not isinstance(scene, dict):
        return None, ["장면 설명이 JSON 객체가 아니에요"], []
    if scene.get("version") not in VERSIONS or isinstance(scene["version"], bool):
        c.bad("version", f"{VERSION}이어야 해요")
    else:
        c.version = int(scene["version"])
    things, cast = c.rows("things", scene.get("things"), MAX_THINGS), c.rows("cast", scene.get("cast"), MAX_CAST)
    named = []
    for rows, table, aliases, group in ((things, THINGS, ALIASES, "things"), (cast, CAST, CAST_ALIASES, "cast")):
        for where, row in rows:
            before = len(c.problems)
            kind = c.pick(f"{where}.kind", row.get("kind"), table, None, aliases)
            if len(c.problems) > before and group == "things":
                c.problems[-1] += ". 목록에 없는 물건은 kind를 build로 하고 parts로 지어 주세요"
            name = c.name(where, row.get("id"), row["kind"].strip().lower() if isinstance(row.get("kind"), str) and NAME.fullmatch(row["kind"].strip().lower()) else kind)
            c.ids[name], c.kinds[name] = THINGS[kind][3] if group == "things" else "actor", kind
            named.append((group, where, row, name))
    out = {"version": c.version, "set": c.setting(scene.get("set")), "things": [c.thing(w, r, n) for g, w, r, n in named if g == "things"],
           "cast": [c.actor(w, r, n) for g, w, r, n in named if g == "cast"]}
    if not named and not c.moon:
        c.bad("things", "things와 cast가 모두 비었어요. 보여 줄 것을 하나는 넣어 주세요")
    _loops(c, out)
    people = [a["id"] for a in out["cast"]]
    c.where = out["set"]["kind"]
    for i, thing in enumerate(out["things"]):
        if thing["kind"] == "ladder" and c.where in CEILED:
            c.bad(f"things[{i}]", f"긴 사다리는 천장이 없는 곳에만 세울 수 있어요. set의 kind를 {', '.join(MOONLIT['big'])} 가운데 하나로 해 주세요")
    acts = []
    for i, (where, row) in enumerate(c.rows("acts", scene.get("acts"), MAX_ACTS, spare=1)):
        act = c.act(where, row, people)
        if act:
            acts.append({**act, "n": i})
    c.rung(out, acts)
    if not c.problems:
        c.held(acts, people)
        if c.version > 1:
            c.advise(out, acts)
    out["acts"] = [{k: v for k, v in act.items() if k != "n" and v is not None} for act in acts]
    shots = [c.shot(where, row) for where, row in c.rows("camera", scene.get("camera") or [{}], MAX_SHOTS)]
    shots.sort(key=lambda s: s["start"])
    if shots:
        shots[0]["start"] = 0.0
    if c.version > 1:
        for shot in shots:
            shot["look"] = [*shot["look"], *c.aims(out["acts"], out["things"], shot["look"])][:5] if shot.pop("whole") else shot["look"]
    out["camera"] = shots
    out["note"] = scene["note"][:500] if isinstance(scene.get("note"), str) else ""
    c.extra("장면", scene, ("version", "set", "things", "cast", "acts", "camera", "note"))
    return (None if c.problems else out), c.problems, c.warnings


def _loops(c, out):
    """자리가 서로를 가리켜 끝나지 않는 것(a는 b 곁, b는 a 곁)."""
    base = {row["id"]: next((row["at"][k] for k in ("by", "on", "in") if k in row["at"]), None) if isinstance(row["at"], dict) else None for row in out["things"] + out["cast"]}
    for name in base:
        seen, here = {name}, base[name]
        while here:
            if here in seen:
                c.bad(f"{name}.at", f"자리가 서로를 가리켜요({name} ↔ {here}). 하나는 \"center\"처럼 스스로 자리를 정해 주세요")
                return
            seen.add(here)
            here = base.get(here)


def normalize(scene):
    clean, problems, _ = check(scene)
    if problems:
        raise SceneError(problems)
    return clean


def scene_hash(scene):
    """정리한 설명의 해시(16자). note는 그림에 영향이 없어 뺀다."""
    clean = {k: v for k, v in normalize(scene).items() if k != "note"}
    return hashlib.sha256(json.dumps(["blocks", engine(clean), clean], sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()[:16]


def frame_count(seconds, fps):
    if not _num(seconds) or not SECONDS[0] <= seconds <= SECONDS[1]:
        raise SceneError([f"장면 초는 {SECONDS[0]}~{SECONDS[1]}이어야 해요"])
    return max(1, round(seconds * fps))


EXAMPLE = {
    "version": VERSION, "set": {"kind": "room", "time": "day", "tone": "warm"},
    "things": [{"id": "bowl", "kind": "bowl", "at": "back left", "color": "silver", "fill": "kibble"}, {"id": "bite", "kind": "kibble", "at": {"in": "bowl"}},
               {"id": "sofa", "kind": "sofa", "at": "right", "face": "left"}],
    "cast": [{"id": "dog", "kind": "dog", "at": {"by": "bowl"}, "face": "bowl", "color": "orange", "collar": "red"},
             {"id": "mom", "kind": "adult", "at": {"on": "sofa"}, "pose": "sit", "hair": "long"}],
    "acts": [{"who": "dog", "do": "eat", "what": "bowl", "start": 0, "end": .16}, {"who": "dog", "do": "grab", "what": "bite", "start": .16, "end": .28},
             {"who": "dog", "do": "walk", "to": {"by": "mom"}, "start": .3, "end": .68}, {"who": "dog", "do": "drop", "start": .7, "end": .82},
             {"who": "dog", "do": "look", "to": "mom", "start": .82}, {"who": "dog", "do": "wag", "start": .66}, {"who": "mom", "do": "look", "to": "dog", "start": .3}],
    "camera": [{"look": "dog", "move": "follow"}]}


def describe():
    """Claude 지시문에 그대로 넣는 설명. 위 표에서 만든다."""
    def pairs(table):
        return ", ".join(f"{k}({v})" for k, v in table.items())

    def look(key):
        return ", ".join(f"{k}({text}{'' if options == 'color' else ': true|false' if options is None else ': ' + '|'.join(options)})" for k, (_, options, text) in LOOKS[key].items())
    groups = {}
    for name, (text, _, _, has) in THINGS.items():
        for word in has.split() or ["그 밖"]:
            groups.setdefault(word, []).append(f"{name}({text})")
    titles = {"seat": "앉을 수 있는 것", "on": "위에 놓을 수 있는 것", "in": "안에 담는 것(fill: " + "|".join(FILLS) + ")", "small": "물거나 들 수 있는 것", "flat": "바닥에 까는 것", "wall": "벽에 붙는 것", "flow": "흐르는 것", "그 밖": "그 밖"}
    rows = [
        "장면을 블록 장난감 인형극처럼 적는 JSON이다. 숫자 좌표가 아니라 이름으로 '누가 언제 어디로 가서 무엇을 한다'를 적으면 엔진이 거리·걸음·관절·카메라를 셈해 3D로 그린다.",
        f'{{"version":{VERSION}, "set":{{...}}, "things":[...], "cast":[...], "acts":[...], "camera":[...], "note":"무엇을 보이려는 장면인지 한 줄"}}',
        f"set: kind={pairs(SETS)}; time={pairs(TIMES)}; tone={pairs(TONES)}; wall·floor=빛깔(없어도 됨); decor=false면 딸린 장식을 뺀다; flood={{\"height\":물 높이 m(발목 0.1, 어른 무릎 0.35, 허리 0.65, 가슴 0.9), \"from\":처음 높이(기본 0), \"start\"·\"end\":0~1, \"color\", \"waves\":0~1}}(방·마당이 물이나 국물에 잠김. 앞 장면에서 이미 찼으면 from을 height와 같게. 방을 채우는 물은 build가 아니라 이것으로); moon={pairs(MOONS)}. 창·화분 같은 장식은 세트에 이미 있으니 things에는 이야기에 필요한 것만 적는다.",
        f"빛깔: 이름({', '.join(COLORS)}) 또는 \"#rrggbb\".",
        f"자리(at·to): \"{'" · "'.join(SPOTS)}\"(화면에서 본 칸. back은 멀리) · {{\"by\":이름,\"side\":\"left\"}}(그 곁. side는 화면 쪽이고 없으면 그것의 앞) · "
        "{\"on\":이름} · {\"in\":이름} · [x,z](m, x는 오른쪽·z는 화면 앞. 꼭 필요할 때만. 방은 가로·세로 약 -2~2). 이름만 적으면 그 곁이다.",
        "things: {\"id\":영어 이름, \"kind\", \"at\", \"face\"(보는 쪽: front|back|left|right 또는 이름), \"size\"(0.3~3배), \"color\", \"accent\"(둘째 빛깔)}. 최대 " + f"{MAX_THINGS}개",
        *(f"  - {titles[word]}: {', '.join(names)}" for word, names in groups.items()),
        "  - 물건에는 더 적을 수 있다: \"lift\"(바닥이나 놓인 곳에서 띄울 높이 m), \"moves\"·\"sway\"·\"show\"(시간에 따라 바뀜. build의 조각에도 하나하나 쓴다. 인물에는 못 쓴다).",
        f"  - 음식: 그릇·냄비·양동이·욕조·물탱크의 fill에 ramen(국물 라면. 달걀·파가 얹힘)·noodles(건진 면)·broth(라면 국물)·kimchi를 쓴다. topping은 얹는 것 목록: {pairs(TOPPINGS)}. 예: {{\"id\":\"pot\",\"kind\":\"pot\",\"fill\":\"water\",\"topping\":[\"noodle_block\"]}}. "
        "젓가락에 걸린 면은 {\"kind\":\"chopsticks\",\"fill\":\"noodles\"}. 면을 build로 짓지 않는다.",
        "  - 손에 잡을 물건은 탁자나 바닥에 놓는다. lift로 공중에 띄워 두고 grab·reach·eat를 하면 엔진이 가까운 탁자나 바닥에 내려놓는다(물에 떠 있는 것은 sway float). 처음부터 손에 들고 있으면 \"at\":{\"by\":그 사람}, \"lift\":0.65에 두고 start 0에 grab한다.",
        f"    - moves: [{{\"start\":0~1, \"end\":0~1, \"to\":가서 놓일 자리 | \"shift\":[오른쪽,위,앞] m(처음 자리에서), \"grow\":몇 배(숫자 하나나 [너비,높이,깊이], 처음 크기 기준), \"hold\":커질 때 붙박인 쪽({'|'.join(HOLDS)}. 기본 bottom), "
        f"\"turn\":[x,y,z] 도, \"pace\":{pairs(PACES)}}}]. 적은 것만 바뀌고 다음 줄까지 그대로 있는다. 조각에는 to 대신 shift. 최대 {MAX_MOVES}줄. 스스로 움직이는 것에만 쓴다(인물이 옮기는 것은 grab·drop).",
        f"    - sway: {pairs(SWAYS)}. 세기는 {{\"how\":\"float\",\"size\":0~1}}.",
        "    - show: [언제부터,언제까지]. 그 밖의 때는 없다. 나타날 때 톡 커지고 사라질 때 톡 줄어든다.",
        "    - 움직이는 물건 위의 인물과 물건은 함께 움직인다(탈것). 배에 태우기: {\"id\":\"boat\",\"kind\":\"boat\",\"at\":\"left\",\"sway\":\"float\",\"moves\":[{\"start\":0,\"end\":0.9,\"to\":\"right\"}]}, 인물은 \"at\":{\"on\":\"boat\"}. 타고 있는 동안에는 walk를 쓰지 않는다(쓰면 내린다).",
        "  - 흐르는 것 stream·smoke·fire는 흐름·일렁임이 저절로 나온다. at에 {\"on\":이름}을 쓰면 물건이나 사람 머리(stream은 입) 위에서 난다. size로 굵기·크기, show로 언제 나올지.",
        "    - 물줄기: {\"id\":\"water\",\"kind\":\"stream\",\"at\":\"left\",\"lift\":1.2,\"to\":{\"in\":\"pot\"},\"arc\":0.2,\"show\":[0.2,0.8]}. at에서 나와 to까지 자라며 떨어진다. to가 없으면 바로 아래 바닥. arc는 위로 솟는 높이 m. 사람 머리·몸에 닿으면 갈라져 흘러내린다. at에 {\"on\":\"shower\"}(sink·washbasin도)를 쓰면 그 물 나오는 데서 떨어진다.",
        "    - 냄비의 김: {\"id\":\"steam\",\"kind\":\"smoke\",\"at\":{\"in\":\"pot\"},\"color\":\"white\",\"size\":0.6} · 불: {\"id\":\"flame\",\"kind\":\"fire\",\"at\":\"right\",\"moves\":[{\"start\":0.2,\"end\":0.7,\"grow\":2.5}]}",
        "    - 떨어지는 것: {\"id\":\"apple\",\"kind\":\"apple\",\"at\":\"center\",\"lift\":2,\"moves\":[{\"start\":0.2,\"end\":0.35,\"to\":\"center\",\"pace\":\"fall\"}]} · 부풀어 넘치는 면: {\"id\":\"heap\",\"kind\":\"noodle_pile\",\"at\":{\"in\":\"pot\"},\"sway\":\"wobble\",\"moves\":[{\"start\":0,\"end\":0.8,\"grow\":[1.4,2.2,1.4]}]}",
        "  - build의 parts: [{\"shape\":" + "|".join(SHAPES) + ", \"size\":[너비,높이,깊이] m, \"at\":[오른쪽,가운데 높이,앞] m, \"color\", \"round\":0~1(모서리 둥글기), \"turn\":[x,y,z] 도, "
        "\"top\":위쪽 굵기 비율(rod·tub), \"finish\":" + "|".join(FINISHES) + f"}}]. 바닥은 높이 0. 어른 키가 1.4m, 강아지 키가 0.7m다. 최대 {MAX_PARTS}조각",
        f"cast: {{\"id\", \"kind\":{pairs(CAST)}, \"at\", \"face\", \"pose\":{pairs(POSES)}, \"size\"(0.5~1.6배)}}. 최대 {MAX_CAST}명",
        f"  - 동물의 생김새: {look('beast')}", f"  - 사람의 생김새: {look('person')}", f"  - 토끼의 생김새: {look('rabbit')}",
        f"acts: {{\"who\":이름, \"do\":행동, \"start\":0~1, \"end\":0~1, ...}}. 시각은 장면 길이의 비율이다. 최대 {MAX_ACTS}개. 행동:"]
    for name, (text, able, need, may, body, _) in ACTS.items():
        more = " · ".join([*(f"{k} 꼭" for k in need), *(f"{k} 써도 됨" for k in may)])
        rows.append(f"  - {name}: {text}" + (f" [{more}]" if more else "") + ("" if len(able) == 2 else " (동물만)" if able == "b" else " (사람·토끼만)") + (" *" if body else ""))
    rows += [
        "  - *표는 몸을 다 쓰는 행동이라 한 사람 것끼리는 차례로 이어진다. 나머지(look·wag·joy·tilt…)는 걷거나 앉은 채로 겹쳐 쓴다.",
        "  - **붓기·넣기·쌓기·문 두드리기·치기·찧기·사다리 오르기는 행동 하나로 적는다**(물줄기·차오름·열리는 문·쌓이는 자리·닿는 천장과 반죽·짚는 사다리 칸은 엔진이 그린다. stream·show·moves로 흉내 내지 않는다). 곁까지 걸어가는 것도 2m 안이면 저절로 한다. pour·add·stack·strike·pound는 what에 적은 것을 처음부터 들고 있는 것으로 보므로 grab이 없어도 된다(놓여 있던 것을 집어서 하려면 grab을 먼저).",
        "    - 붓기: {\"who\":\"mom\",\"do\":\"pour\",\"what\":\"bottle\",\"to\":\"pot\",\"fill\":\"water\",\"start\":0.1,\"end\":0.7}. 받는 것의 fill에는 **붓기 전에** 담겨 있던 것만 적는다(비었으면 적지 않는다).",
        "    - 넣기: {\"who\":\"mom\",\"do\":\"add\",\"what\":\"bag\",\"to\":\"pot\",\"makes\":\"ramen\",\"start\":0.2,\"end\":0.6}. 봉지를 기울여 면만 쏟으려면 라면 봉지를 pour한다.",
        "    - 문 두드리기: things에 {\"id\":\"door\",\"kind\":\"door\",\"at\":\"center\"}, {\"who\":\"dad\",\"do\":\"knock\",\"to\":\"door\",\"answer\":\"neighbor\",\"start\":0,\"end\":0.6}. 나온 사람의 talk·feel은 end 뒤에 적는다.",
        "    - 초인종 누르기: things에 {\"id\":\"door\",\"kind\":\"door\",\"at\":\"center\"}, {\"id\":\"bell\",\"kind\":\"doorbell\",\"at\":{\"by\":\"door\"}}, {\"who\":\"dad\",\"do\":\"knock\",\"to\":\"bell\",\"answer\":\"bunny\",\"start\":0,\"end\":0.6}. 달 위(set moon)에서도 똑같이 적는다.",
        "    - 떡 찧기: things에 {\"id\":\"mortar\",\"kind\":\"mortar\",\"at\":\"center\"}, {\"id\":\"pestle\",\"kind\":\"pestle\"}, {\"who\":\"bunny\",\"do\":\"pound\",\"what\":\"pestle\",\"to\":\"mortar\",\"start\":0}. 찧으면서 talk도 된다.",
        "    - 사다리 오르기: set에 \"moon\":\"big\", things에 {\"id\":\"ladder\",\"kind\":\"ladder\",\"at\":\"center\"}, 오를 사람마다 {\"who\":\"dad\",\"do\":\"climb\",\"to\":\"ladder\",\"start\":0}, 붙잡아 줄 사람은 {\"who\":\"mom\",\"do\":\"steady\",\"to\":\"ladder\",\"start\":0}. 화면에서 크게 보이게 오르는 사람은 둘까지가 알맞다.",
        "    - 매트 깔기: mat은 손에 들 수 없으니 얇은 판을 build로 지어 들고 있다가 내려놓는다. things에 {\"id\":\"pad\",\"kind\":\"build\",\"at\":{\"by\":\"mom\"},\"lift\":0.65,\"parts\":[{\"shape\":\"box\",\"size\":[0.62,0.04,0.56],\"at\":[0,0.02,0],\"color\":\"mint\"}]}, {\"who\":\"mom\",\"do\":\"grab\",\"what\":\"pad\",\"start\":0,\"end\":0.02}, {\"who\":\"mom\",\"do\":\"drop\",\"what\":\"pad\",\"to\":[0.4,0.2],\"start\":0.1,\"end\":0.4}.",
        "    - 큰 달: set에 \"moon\"을 적으면 look의 to와 camera의 look에 \"moon\"을 쓸 수 있고(달을 올려다봄), camera를 비워 두면 사람과 달을 함께 담는다. 빌라에 얹힌 달만 보이려면 {\"set\":{\"kind\":\"alley\",\"moon\":\"roof\"},\"camera\":[{\"look\":\"moon\"}]}.",
        "    - 쌓기: 저마다 제 봉지를 들고 {\"who\":\"dad\",\"do\":\"stack\",\"what\":\"bag1\",\"to\":\"table\"}, {\"who\":\"mom\",\"do\":\"stack\",\"what\":\"bag2\",\"to\":\"table\"}처럼 to를 같게 적는다.",
        "    - 치기: {\"who\":\"dad\",\"do\":\"strike\",\"what\":\"broom\",\"to\":\"ceiling\",\"times\":3,\"start\":0.1,\"end\":0.7}. what은 손에 드는 것이면 무엇이든(broom·stick·back_scratcher·ladle·spatula가 알맞다). 천장·벽은 안(" + "·".join(CEILED) + ")에만 있다. "
        "**천장을 build의 판이나 상자로 흉내 내지 않는다**: 이 행동을 쓰면 벽과 이어진 천장이 화면에 보이고, 손이 닿지 않으면 엔진이 천장을 낮추거나 디딤대를 놓는다.",
        "    - 문을 열었더니 안에서 치고 있는 장면: 문 밖이 아니라 **집 안**에서 보여 준다. things에 {\"id\":\"door\",\"kind\":\"door\",\"at\":\"left\",\"open\":1}, 문을 연 사람은 {\"at\":{\"by\":\"door\"}}에서 치는 사람을 look하고, 치는 사람은 \"right\"에서 start 0부터 strike한다.",
        "  - 멀리 있는 것을 물거나 앉으려면 먼저 walk로 그 곁에 간다. 문 것은 drop·give를 할 때까지 저절로 따라다닌다. 거리에 비해 시간이 짧으면 뛰고, 그래도 모자라면 덜 간다(보통 걸음은 1초에 강아지 0.7m·어른 0.9m).",
        "  - 5초 장면이면 큰 행동은 2~4개가 알맞다. 첫 1초 안에 눈에 띄는 움직임을 두고, 끝에는 0.5초쯤 표정을 보여 준다. 가만있는 인물에게도 look 하나는 준다.",
        "  - 숨쉬기·눈 깜박임·작은 흔들림, 걸을 때 늦게 따라오는 귀와 머리카락은 엔진이 저절로 넣으니 적지 않는다. pet은 손이 닿지 않으면 조금 다가가서 쓰다듬는다(멀면 walk를 먼저).",
        f"camera: [{{\"start\":0, \"look\":이름 또는 [이름들], \"size\":{pairs(SIZES)}, \"from\":{'|'.join(FROMS)}, \"height\":{pairs(HEIGHTS)}, \"move\":{pairs(MOVES)}}}]. "
        "**size·from·height는 적지 않는 것이 기본이다**: 엔진이 찍을 사람들이 화면에 꽉 차고 행동하는 사람의 얼굴이 보이는 크기와 쪽을 고른다. 얼굴만·물건만 크게처럼 꼭 정할 까닭이 있을 때만 적는다(적으면 그대로 따른다). "
        f"보통 하나, 최대 {MAX_SHOTS}개(start마다 컷이 바뀐다). 자막은 화면 높이 50~65%에 얹히므로 엔진이 주인공을 그 위에 둔다.",
        "하지 말 것: 글자·간판 문구·로고(그릴 수 없다), 여섯 명 넘는 무리, 화면 밖에서 벌어지는 일.",
        "보기: " + json.dumps(EXAMPLE, ensure_ascii=False, separators=(",", ":"))]
    return "\n".join(rows)
