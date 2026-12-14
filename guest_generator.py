# -*- coding: utf-8 -*-
# ==============================================================================
#  MATRIX BR RANK GLORY — Guest Generator (Ultra-Fast Parallel + MXL Core)
#  Drop-in replacement for guest_generator.py
#  Public API:
#      - AccountGenerator.generate_batch(...)
#      - build_login_and_data_payloads(...)
# ==============================================================================

import os
import sys
import json
import time
import random
import string
import hashlib
import hmac
import uuid
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

import requests
import urllib3
from requests.adapters import HTTPAdapter
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

try:
    import blackboxprotobuf
except ImportError:
    try:
        os.system("pip install blackboxprotobuf -q")
        import blackboxprotobuf
    except Exception:
        blackboxprotobuf = None

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


# ─────────────────────────────────────────────────────────────────────────────
#  CONSTANTS
# ─────────────────────────────────────────────────────────────────────────────
URL_GUEST_REGISTER = "https://ffmconnect.live.gop.garenanow.com/api/v2/oauth/guest:register"
URL_TOKEN_GRANT    = "https://ffmconnect.live.gop.garenanow.com/api/v2/oauth/guest/token:grant"

MAIN_KEY = bytes.fromhex(
    '326565343438313965396234353938383435313431303637'
    '6232383136323138373464306435643761663964386637653030'
    '6331653534373135623764316533'
)
AES_KEY = bytes([89, 103, 38, 116, 99, 37, 68, 69, 117, 104, 54, 37, 90, 99, 94, 56])
AES_IV  = bytes([54, 111, 121, 90, 68, 114, 50, 50, 69, 51, 121, 99, 104, 106, 77, 37])
CLIENT_SECRET = "2ee44819e9b4598845141067b281621874d0d5d7af9d8f7e00c1e54715b7d1e3"
APP_ID        = 100067
RELEASE_VER   = "OB55"

GAME_VERSION     = "1.132.21"
APP_VERSION_CODE = "2019121229"
CLIENT_PKG       = "com.dts.freefireth"


# ─────────────────────────────────────────────────────────────────────────────
#  REGION SUPPORT
# ─────────────────────────────────────────────────────────────────────────────
REGION_LANG = {
    "ME": "ar", "IND": "hi", "ID": "id", "VN": "vi", "TH": "th",
    "BD": "bn", "PK": "ur", "TW": "zh", "CIS": "ru", "SAC": "es", "BR": "pt",
    "NA": "en", "SG": "en", "US": "en",
}
SUPPORTED_REGIONS = ["IND", "ID", "VN", "BD", "PK", "TW", "ME", "TH", "CIS", "SAC"]

REGION_CITY = {
    "IND": (b"New Delhi", b"DL"),
    "ID":  (b"Jakarta",   b"JK"),
    "VN":  (b"Hanoi",     b"HN"),
    "BD":  (b"Dhaka",     b"DHA"),
    "PK":  (b"Karachi",   b"SD"),
    "TW":  (b"Taipei",    b"TPE"),
    "ME":  (b"Riyadh",    b"01"),
    "TH":  (b"Bangkok",   b"BKK"),
    "CIS": (b"Moscow",    b"MOW"),
    "SAC": (b"Bogota",    b"DC"),
    "BR":  (b"Sao Paulo", b"SP"),
}

INDIAN_IPS = [
    "49.36.180.10", "49.36.180.22", "49.36.181.15", "49.36.182.45",
    "103.87.24.10", "103.87.24.25", "103.87.25.14", "103.87.25.30",
    "115.99.10.20", "115.99.10.35", "115.99.11.40", "115.99.11.55",
    "49.36.83.10", "49.36.83.22", "49.36.84.15", "49.36.84.30",
    "103.25.12.10", "103.25.12.25", "103.25.13.14", "103.25.13.30",
    "115.99.20.10", "115.99.20.22", "115.99.21.15", "115.99.21.30",
]
BD_IPS = [
    "103.109.214.50", "103.109.214.51", "103.109.214.52",
    "103.109.214.53", "103.109.214.54", "103.109.214.55",
    "103.109.214.56", "103.109.214.57", "103.109.214.58",
    "103.109.214.59", "103.109.214.60", "103.109.214.61",
]


def get_major_base(region, is_ghost=False):
    region_upper = (region or "IND").upper()
    if region_upper in ["ME", "TH"]:
        return "loginbp.common.ggbluefox.com"
    return "loginbp.ppmainecoonghj.com"


# ─────────────────────────────────────────────────────────────────────────────
#  TUNING — ultra-fast
# ─────────────────────────────────────────────────────────────────────────────
HTTP_TIMEOUT  = (4, 10)
FAIL_WAIT     = 0.12
MAX_RETRIES   = 5
POOL_CONN     = 500
POOL_MAX      = 1000
PROXY_COOLDOWN_429 = 8
PROXY_COOLDOWN_503 = 15

LOGIN_RETRY_WAIT   = 0.28
REGION_RETRY_WAIT  = 0.5

CONFIG = {
    "nick_prefix":      "ᴍᴀᴛʀɪx",
    "nick_max_len":     12,
    "rarity_threshold": 4,
}

CALLBACK_LOCK = threading.Lock()


# ─────────────────────────────────────────────────────────────────────────────
#  FFPROTO CONSTANTS
# ─────────────────────────────────────────────────────────────────────────────
FIELD_22 = bytes.fromhex(
    "4747524501010100620200001052aa0d669c6a368f08338060d2ee0690053af84a41edcd3558556ec10f24f4"
    "6c93ac64ca41a16732c46a2cb071246a79b8929032f9e1b6f4ef331bd53cabf29b09b97349a46e9863c0314e"
    "1a0d80819fef8aabf03876b3d037db354a7ccb5c1bce96411fb3753f6f50e44c69c4ed617fa30efb8ffc0517"
    "ff2f636739be1f304d999cfd6fd48bf69454199794c3dc88f55a4bdbd66534d5a061359cdfd1fb680cd37918"
    "df9fdb3cf7d80067b0a3506c90063cf62b2ccec11e23913a2fd7c4ef091331967bb518a5ad1e551146b90821"
    "be800883abadde39d6c80a5d798611466c748f075481806c5842ce45e6bd4e3368ec08fe2ec41ceb880cd862"
    "49eb71693f79f0bccf9e590c3fae12519fe08c7a1905d0927690109e0df28574bb14847225db1a59230e6662"
    "ed7730e15ff9a6c815cb41b420edeada735a4b03e181037c37c2c850257311df2f07b0a56e759372cbd0268e"
    "3f13a292ee4373e38ab5096e0342a5e0d7fec6da2bbc265d74baadd2b24ee4f74862f82c21d6694bac53f8ce"
    "80312a30068a6276a641c19b11d0305c6fe2f531ac7de578b29f543697f5c73663e6f23aa15277b6122dcd4d"
    "4171e38f9ac0b173f39c58416a16c5c1f4a35acd065ce78f449cf538a249339e763272d458e4ed86c976591a"
    "9c066b3a37111e44091eb6b5a795249f3e5145db022a6055f2cc675936391312f688f89627845df222a91156"
    "555225be36f9714a0ba50246d0f003bda3c9c1292ab73b4f79635ddd023218eda93a302d79e023404c143965"
    "44a930b98ed54771aca7fec10d095587685b473e81a9619764fad9256529dcd6e911f4f4629612287d4ee3ec"
    "5389f6ec4ec020b0e2aac017232a9197be9e46239ce690fe5d4872b2e98e651510c971667f3aca8b59f3e9d5"
    "0e43"
)

FFI_APK_PATH  = f"/data/app/~~ln8dFa29BUuPBtG4A-WwXQ==/{CLIENT_PKG}-tXx7bnxvKbykwJzwnEHs2Q=="
FFI_LIB_PATH  = FFI_APK_PATH + "/lib/arm64"
FFI_BASE_PATH = FFI_APK_PATH + "/base.apk"
FFI_APK_HASH  = "b8e0cd5e295eee42f5860d3c86e483dd"
FFI_FIELD_94  = ("KqsHT+PFj/2sTPjf+unI9C5rnnStUzOFVqOADw9TI8tgL2bTnmzrBM/dEzyqy4Bt"
                 "AVua+w9mgLRIMrjXa67/qXm0pz5uQWsxC6sd8Um7OmMNHRmy")
FFI_HOTUPDATE = ("https://dl-bs.ggpolarbear.com/live/ABHotUpdates/"
                 "|https://core-bs.ggpolarbear.com/live/ABHotUpdates/"
                 "|ac2c27398b1d5d95a4b6b6e04fa94066")
FFI_FIELD_107 = "1.7808b26c4b1c200c"
FFI_FIELD_57  = "7428b253defc164018c604a1ebbfebdf"
FFI_JSON_ETC2 = '{"cur_rate":[60,45,90],"support_etc2":false}'
FFI_FIELD_102 = "4455414f055f5f0336"
FFI_DEFAULT_IP = "103.109.214.50"


HEADERS_MSDK = {
    "User-Agent": "GarenaMSDK/4.0.44(ASUS_AI2501_B ;Android 12;en;US;app 2.132.1 2019118525;)",
    "Content-Type": "application/json; charset=utf-8",
    "Connection": "keep-alive",
}
HEADERS_LOGINBP = {
    'Host': 'loginbp.ppmainecoonghj.com',
    'User-Agent': 'UnityPlayer/2018.4.12f1 (UnityWebRequest/1.0, libcurl/8.5.0-DEV)',
    'Accept': '*/*', 'Accept-Encoding': 'deflate, gzip',
    'Authorization': 'Bearer', 'X-GA': 'v1 1',
    'ReleaseVersion': RELEASE_VER,
    'Content-Type': 'application/x-www-form-urlencoded',
    'X-Unity-Version': '2018.4.12f1',
}


def make_login_headers(region, is_ghost=False):
    base = get_major_base(region, is_ghost)
    hdr = dict(HEADERS_LOGINBP)
    hdr["Host"] = base
    hdr["X-GA-SV"] = str(int(time.time()))
    return hdr, base


# ─────────────────────────────────────────────────────────────────────────────
#  GLOBAL SESSION
# ─────────────────────────────────────────────────────────────────────────────
GLOBAL_SESSION = None
SESSION_LOCK = threading.Lock()


def get_session():
    global GLOBAL_SESSION
    if GLOBAL_SESSION is None:
        with SESSION_LOCK:
            if GLOBAL_SESSION is None:
                s = requests.Session()
                s.verify = False
                adapter = HTTPAdapter(
                    pool_connections=POOL_CONN,
                    pool_maxsize=POOL_MAX,
                    max_retries=0,
                    pool_block=False,
                )
                s.mount("https://", adapter)
                s.mount("http://", adapter)
                GLOBAL_SESSION = s
    return GLOBAL_SESSION


def prewarm_session():
    """Warm up the TLS connections before batch to shave off cold-start latency."""
    try:
        s = get_session()
        s.get("https://100067.connect.garena.com/", timeout=2.5, verify=False)
    except Exception:
        pass
    try:
        base = get_major_base("BD")
        s = get_session()
        s.head(f"https://{base}/", timeout=2.5, verify=False)
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
#  NAME / PASSWORD / IP
# ─────────────────────────────────────────────────────────────────────────────
WRAPPING_PAIRS = [
    ('\u2764', '\u2765'), ('\u300e', '\u300f'), ('\u300c', '\u300d'),
    ('\u300a', '\u300b'), ('\u3010', '\u3011'), ('\u3014', '\u3015'),
    ('\u2665', '\u2661'), ('\u2726', '\u2727'), ('\u2736', '\u2737'),
    ('\u2738', '\u2739'), ('\u273a', '\u273b'), ('\u26ab', '\u26aa'),
]
SINGLE_SYMBOLS = [
    '\u2606', '\u2605', '\u2727', '\u2726', '\u2729', '\u272a', '\u272b',
    '\u2661', '\u2665', '\u2764', '\u2724', '\u2725', '\u2726',
    '\u2192', '\u2190', '\u2191', '\u2193', '\u2194', '\u2195',
]


def generate_exponent():
    exp_digits = {
        '0': '\u2070', '1': '\u00b9', '2': '\u00b2', '3': '\u00b3',
        '4': '\u2074', '5': '\u2075', '6': '\u2076', '7': '\u2077',
        '8': '\u2078', '9': '\u2079',
    }
    num = random.randint(1, 9999)
    return ''.join(exp_digits[d] for d in f"{num:04d}")


def gen_password():
    return hashlib.sha256(
        ''.join(random.choice(string.ascii_letters + string.digits)
                for _ in range(32)).encode()
    ).hexdigest().upper()


def gen_nickname():
    """Free Fire nickname: ᴍᴀᴛʀɪx followed by four random superscript digits."""
    superscript = {
        '0': '\u2070', '1': '\u00b9', '2': '\u00b2', '3': '\u00b3',
        '4': '\u2074', '5': '\u2075', '6': '\u2076', '7': '\u2077',
        '8': '\u2078', '9': '\u2079',
    }
    digits = ''.join(random.choice(string.digits) for _ in range(4))
    suffix = ''.join(superscript[d] for d in digits)
    return ('ᴍᴀᴛʀɪx' + suffix).encode('utf-8')


def pick_unique_ips(region_upper, count):
    pool = BD_IPS if region_upper == "BD" else INDIAN_IPS
    shuffled = list(pool)
    random.shuffle(shuffled)
    ips = []
    for i in range(count):
        ips.append(shuffled[i % len(shuffled)])
    return ips


# ─────────────────────────────────────────────────────────────────────────────
#  CRYPTO
# ─────────────────────────────────────────────────────────────────────────────
def enc_aes(data):
    return AES.new(AES_KEY, AES.MODE_CBC, AES_IV).encrypt(pad(data, AES.block_size))


def encode_f14(s):
    ks = [0x30,0x30,0x30,0x32,0x30,0x31,0x37,0x30,
          0x30,0x30,0x30,0x30,0x32,0x30,0x31,0x37,
          0x30,0x30,0x30,0x30,0x30,0x32,0x30,0x31,
          0x37,0x30,0x30,0x30,0x30,0x30,0x32,0x30]
    return bytes(ord(c) ^ ks[i % len(ks)] for i, c in enumerate(s))


# ─────────────────────────────────────────────────────────────────────────────
#  PROTOBUF TYPEDEFS
# ─────────────────────────────────────────────────────────────────────────────
def _tf(t):
    return {'type': t, 'name': ''}


typedef_login = {
    '3':_tf('bytes'),'4':_tf('bytes'),'5':_tf('int'),
    '7':_tf('bytes'),'8':_tf('bytes'),'9':_tf('bytes'),
    '10':_tf('bytes'),'11':_tf('bytes'),'12':_tf('int'),
    '13':_tf('int'),'14':_tf('bytes'),'15':_tf('bytes'),
    '16':_tf('int'),'17':_tf('bytes'),'18':_tf('bytes'),
    '19':_tf('bytes'),'20':_tf('bytes'),'21':_tf('bytes'),
    '22':_tf('bytes'),'23':_tf('bytes'),'24':_tf('bytes'),
    '25':_tf('bytes'),'26':_tf('bytes'),'29':_tf('bytes'),
    '30':_tf('int'),'41':_tf('bytes'),'42':_tf('bytes'),
    '57':_tf('bytes'),'60':_tf('int'),'61':_tf('int'),
    '62':_tf('int'),'64':_tf('int'),
    '65':_tf('int'),'66':_tf('int'),'67':_tf('int'),
    '73':_tf('int'),'74':_tf('bytes'),'76':_tf('int'),
    '77':_tf('bytes'),'78':_tf('int'),'79':_tf('int'),
    '81':_tf('bytes'),'83':_tf('bytes'),'85':_tf('int'),
    '86':_tf('bytes'),'87':_tf('int'),'88':_tf('int'),
    '90':_tf('bytes'),'91':_tf('bytes'),
    '92':_tf('int'),'93':_tf('bytes'),'94':_tf('bytes'),
    '95':_tf('int'),'96':_tf('bytes'),'97':_tf('int'),
    '99':_tf('bytes'),'100':_tf('bytes'),'102':_tf('bytes'),
    '104':_tf('int'),'105':_tf('int'),'106':_tf('bytes'),
    '107':_tf('bytes'),
}
typedef_reg = {
    '1':_tf('bytes'),'2':_tf('bytes'),'3':_tf('bytes'),
    '5':_tf('int'),'6':_tf('int'),'7':_tf('int'),
    '13':_tf('int'),'14':_tf('bytes'),'15':_tf('bytes'),
    '16':_tf('int'),'20':_tf('bytes'),'21':_tf('int'),
    '22':_tf('bytes'),
}
typedef_newbie = {'1':_tf('int'),'2':_tf('int'),'3':_tf('int')}


# ─────────────────────────────────────────────────────────────────────────────
#  PROTOBUF DECODE
# ─────────────────────────────────────────────────────────────────────────────
def _decode_pb_minimal(data):
    result = {}
    offset = 0
    n = len(data)
    while offset < n:
        tag = 0
        shift = 0
        while offset < n:
            b = data[offset]; offset += 1
            tag |= (b & 0x7F) << shift
            if not (b & 0x80):
                break
            shift += 7
            if shift > 35:
                return result
        if tag == 0:
            break
        field = tag >> 3
        wt = tag & 0x7
        if wt == 0:
            val = 0; shift = 0
            while offset < n:
                b = data[offset]; offset += 1
                val |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
                if shift > 63:
                    return result
            result[field] = val
        elif wt == 2:
            length = 0; shift = 0
            while offset < n:
                b = data[offset]; offset += 1
                length |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
                if shift > 28:
                    return result
            if length > n - offset:
                break
            value = data[offset:offset+length]; offset += length
            try:
                result[field] = value.decode('utf-8')
            except UnicodeDecodeError:
                result[field] = value
        elif wt == 5:
            offset += 4
        elif wt == 1:
            offset += 8
        else:
            break
    return result


def _extract_login_fields(raw):
    best = {}
    best_score = -1
    for off in [0, 4, 8, 12, 16, 20, 24, 32, 48, 64, 80, 96, 128]:
        if off >= len(raw):
            continue
        try:
            fields = _decode_pb_minimal(raw[off:])
        except Exception:
            continue
        if not fields:
            continue
        score = len(fields)
        if 8 in fields:  score += 100
        if 10 in fields: score += 50
        if score > best_score:
            best = fields
            best_score = score
    return best


def _extract_jwt_text(raw_text):
    if not raw_text:
        return ""
    j = raw_text.find("eyJ")
    if j == -1:
        return ""
    m = re.match(r'eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+', raw_text[j:])
    return m.group(0) if m else ""


def _extract_key_iv(fields):
    for kf, vf in ((22, 23), (24, 25), (6, 7)):
        k = fields.get(kf)
        v = fields.get(vf)
        if (isinstance(k, (bytes, bytearray)) and len(k) == 16
                and isinstance(v, (bytes, bytearray)) and len(v) == 16):
            return bytes(k), bytes(v)
    return AES_KEY, AES_IV


# ─────────────────────────────────────────────────────────────────────────────
#  LOGIN META
# ─────────────────────────────────────────────────────────────────────────────
def _build_login_meta(open_id, access_token, region="BD",
                      for_get_login=False, account_ip=None,
                      game_version=None, app_version_code=None):
    region_upper = (region or "BD").upper()
    lang_code    = REGION_LANG.get(region_upper, "en")

    if not account_ip:
        account_ip = (FFI_DEFAULT_IP if region_upper == "BD"
                      else random.choice(INDIAN_IPS))

    gv  = game_version if game_version else GAME_VERSION
    avc = app_version_code if app_version_code else APP_VERSION_CODE

    meta = {
        3:  datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S").encode(),
        4:  b"free fire",
        5:  1,
        7:  gv.encode() if isinstance(gv, str) else gv,
        8:  b"Android OS 15 / API-35 (AP3A.240617.008/T.R4T2.24e2a71-650ec)",
        9:  b"Handheld",
        10: b"airtel now cirkle",
        11: b"WIFI",
        12: 1666, 13: 750, 14: b"360",
        15: b"ARM64 FP ASIMD AES | 2000 | 8",
        16: 7723,
        17: b"Mali-G52 MC2",
        18: b"OpenGL ES 3.2 v1.r49p1-03bet0.19498e0ae1d5dac223383c39a2e58f04",
        19: f"Google|{uuid.uuid4()}".encode(),
        20: account_ip.encode(),
        21: lang_code.encode(),
        22: open_id.encode(),
        23: b"8",
        24: b"Handheld",
        25: b"realme RMX3710",
        26: region_upper.encode(),
        29: access_token.encode(),
        30: 1,
        41: b"airtel now cirkle",
        42: b"WIFI",
        57: FFI_FIELD_57.encode(),
        60: 225554, 61: 155321, 62: 733, 64: 155845,
        65: 225554, 66: 155845, 67: 225554,
        73: 2,
        74: FFI_LIB_PATH.encode(),
        76: 1,
        77: (FFI_APK_HASH + "|" + FFI_BASE_PATH).encode(),
        78: 3, 79: 2,
        81: b"64",
        83: avc.encode() if isinstance(avc, str) else avc,
        85: 3,
        86: b"OpenGLES2",
        87: 8191, 88: 8,
        92: 9754,
        93: b"android",
        94: FFI_FIELD_94.encode(),
        95: 111207,
        96: FFI_JSON_ETC2.encode(),
        97: 1,
        99: b"4",
        100: b"4",
        102: FFI_FIELD_102.encode(),
        104: 52972, 105: 1,
        106: FFI_HOTUPDATE.encode(),
        "107": FFI_FIELD_107.encode(),
    }

    if for_get_login:
        city, state = REGION_CITY.get(region_upper, (b"Dhaka", b"DHA"))
        meta[85] = 1
        meta[90] = city
        meta[91] = state
        meta[99] = b"0"

    return meta


def _build_get_login_headers(jwt_token, base):
    return {
        'User-Agent': 'UnityPlayer/2018.4.12f1',
        'Content-Type': 'application/x-www-form-urlencoded',
        'Authorization': f'Bearer {jwt_token}',
        'ReleaseVersion': RELEASE_VER,
        'X-GA': 'v1 1',
        'X-GA-SV': str(int(time.time())),
        'X-Unity-Version': '2018.4.12f1',
    }


# ─────────────────────────────────────────────────────────────────────────────
#  REGION BIND & GET LOGIN DATA
# ─────────────────────────────────────────────────────────────────────────────
def choose_region_bind(region, jwt_token, base):
    try:
        region_upper = (region or "IND").upper()
        region_code = "RU" if region_upper == "CIS" else region_upper
        payload_bytes = bytes([0x0A, len(region_code)]) + region_code.encode()
        encrypted_data = enc_aes(payload_bytes)
        headers = _build_get_login_headers(jwt_token, base)
        session = get_session()
        r = session.post(
            f"https://{base}/ChooseRegion",
            data=encrypted_data, headers=headers,
            verify=False, timeout=HTTP_TIMEOUT,
        )
        return r.status_code == 200
    except Exception:
        return False


def get_login_data(open_id, access_token, jwt_token, server_url,
                   region="BD", account_ip=None):
    if not server_url:
        return None
    try:
        base_url = server_url.strip().rstrip("/")
        if not base_url.startswith("http"):
            base_url = f"https://{base_url}"
        url = base_url + "/GetLoginData"
        meta = _build_login_meta(open_id, access_token, region,
                                 for_get_login=True, account_ip=account_ip)
        if blackboxprotobuf is None:
            return None
        payload = enc_aes(blackboxprotobuf.encode_message(meta, typedef_login))
        headers = _build_get_login_headers(jwt_token, base_url)
        r = get_session().post(url, data=payload, headers=headers,
                               verify=False, timeout=HTTP_TIMEOUT)
        if r.status_code != 200:
            return None
        try:
            decoded, _ = blackboxprotobuf.decode_message(r.content)
            return decoded if isinstance(decoded, dict) else None
        except Exception:
            return None
    except Exception:
        return None


def _gd(decoded, key, default=None):
    if not isinstance(decoded, dict):
        return default
    for k in (key, str(key)):
        if k in decoded:
            v = decoded[k]
            if isinstance(v, dict) and "data" in v:
                return v["data"]
            return v
    return default


# ─────────────────────────────────────────────────────────────────────────────
#  REGISTRATION FLOW — single account
# ─────────────────────────────────────────────────────────────────────────────
def register_one(worker_id, region="BD", is_ghost=False, active_mode=True,
                 account_ip=None):
    if blackboxprotobuf is None:
        return None

    session = get_session()

    hdr, base = make_login_headers(region, is_ghost)
    url_login    = f"https://{base}/MajorLogin"
    url_register = f"https://{base}/MajorRegister"
    url_newbie   = f"https://{base}/ChooseNewbieChoice"

    region_upper = (region or "BD").upper()
    lang_code    = REGION_LANG.get(region_upper, "en")
    is_br_or_ghost = is_ghost or region_upper == "BR"

    if not account_ip:
        account_ip = (random.choice(BD_IPS) if region_upper == "BD"
                      else random.choice(INDIAN_IPS))

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            password = gen_password()
            reg_body = json.dumps(
                {"app_id": APP_ID, "client_type": 2, "password": password, "source": 2},
                separators=(",", ":")
            )
            reg_sig = hmac.new(MAIN_KEY, reg_body.encode(), hashlib.sha256).hexdigest()

            r = session.post(URL_GUEST_REGISTER,
                             headers={**HEADERS_MSDK, "Authorization": "Signature " + reg_sig},
                             data=reg_body, verify=False,
                             timeout=HTTP_TIMEOUT)

            if r.status_code == 429:
                time.sleep(PROXY_COOLDOWN_429); continue
            if r.status_code == 503:
                time.sleep(PROXY_COOLDOWN_503); continue
            if r.status_code != 200:
                raise Exception(f"reg HTTP {r.status_code}")

            uid = r.json()["data"]["uid"]

            dev_id = f"02-{uuid.uuid4()}"
            grant_body = {
                "client_id": APP_ID, "client_secret": CLIENT_SECRET,
                "client_type": 2, "device_id": dev_id, "password": password,
                "response_type": "token", "uid": int(uid),
            }
            r2 = session.post(URL_TOKEN_GRANT, headers=HEADERS_MSDK,
                              json=grant_body, verify=False,
                              timeout=HTTP_TIMEOUT)
            if r2.status_code != 200:
                raise Exception(f"grant HTTP {r2.status_code}")
            gd = r2.json()["data"]
            access_token = gd["access_token"]
            open_id      = gd["open_id"]

            nick = gen_nickname()
            reg_msg = {
                '1': nick, '2': access_token.encode(), '3': open_id.encode(),
                '5': 102000007, '6': 4, '7': 1, '13': 1,
                '14': encode_f14(open_id), '15': lang_code.encode(),
                '16': 2, '20': GAME_VERSION.encode(), '21': 1, '22': FIELD_22,
            }
            rr = session.post(url_register, headers=hdr,
                              data=enc_aes(blackboxprotobuf.encode_message(reg_msg, typedef_reg)),
                              verify=False, timeout=HTTP_TIMEOUT)
            if rr.status_code != 200:
                raise Exception(f"majorreg HTTP {rr.status_code}")

            res, _ = blackboxprotobuf.decode_message(rr.content)
            account_id = None
            if isinstance(res, dict):
                account_id = res.get('3') or res.get(b'3') or res.get(3)
            if not account_id:
                raise Exception("no account_id from MajorRegister")

            jwt_token  = ""
            server_url = ""
            login_fields = {}
            for _ in range(3):
                login_meta = _build_login_meta(open_id, access_token, region,
                                               account_ip=account_ip)
                login_enc = enc_aes(blackboxprotobuf.encode_message(login_meta, typedef_login))
                r_login = session.post(url_login, headers=hdr, data=login_enc,
                                       verify=False, timeout=HTTP_TIMEOUT)
                if r_login.status_code == 200:
                    lf = _extract_login_fields(r_login.content)
                    jwt_token  = lf.get(8) or _extract_jwt_text(r_login.text) or ""
                    server_url = lf.get(10) or ""
                    if isinstance(jwt_token, (bytes, bytearray)):
                        jwt_token = jwt_token.decode('utf-8', errors='ignore')
                    if isinstance(server_url, (bytes, bytearray)):
                        server_url = server_url.decode('utf-8', errors='ignore')
                    login_fields = lf
                    if jwt_token:
                        break
                time.sleep(LOGIN_RETRY_WAIT)

            if not jwt_token:
                raise Exception("no JWT from MajorLogin")

            if not server_url and not is_br_or_ghost:
                bound = choose_region_bind(region, jwt_token, base)
                if not bound:
                    raise Exception("ChooseRegion API failed")
                time.sleep(REGION_RETRY_WAIT)
                for _ in range(3):
                    login_meta = _build_login_meta(open_id, access_token, region,
                                                   account_ip=account_ip)
                    login_enc = enc_aes(blackboxprotobuf.encode_message(login_meta, typedef_login))
                    r_login2 = session.post(url_login, headers=hdr, data=login_enc,
                                            verify=False, timeout=HTTP_TIMEOUT)
                    if r_login2.status_code == 200:
                        lf2 = _extract_login_fields(r_login2.content)
                        jwt_token2  = lf2.get(8) or _extract_jwt_text(r_login2.text) or ""
                        server_url2 = lf2.get(10) or ""
                        if isinstance(jwt_token2, (bytes, bytearray)):
                            jwt_token2 = jwt_token2.decode('utf-8', errors='ignore')
                        if isinstance(server_url2, (bytes, bytearray)):
                            server_url2 = server_url2.decode('utf-8', errors='ignore')
                        if server_url2:
                            jwt_token  = jwt_token2 or jwt_token
                            server_url = server_url2
                            login_fields = lf2
                            break
                    time.sleep(LOGIN_RETRY_WAIT)

            if not is_br_or_ghost and not server_url:
                raise Exception("region bind failed (server_url missing)")

            aes_ak, iv_i = _extract_key_iv(login_fields)
            server_time = int(login_fields.get(21) or time.time())

            func_addrs = ""
            info_addrs = ""
            gl_ok = False
            if active_mode and server_url:
                gl_res = get_login_data(open_id, access_token, jwt_token,
                                        server_url, region, account_ip)
                if gl_res is not None:
                    gl_ok = True
                    func_addrs = _gd(gl_res, 14) or ""
                    info_addrs = _gd(gl_res, 32) or ""
                    if isinstance(func_addrs, (bytes, bytearray)):
                        func_addrs = func_addrs.decode('utf-8', errors='ignore')
                    if isinstance(info_addrs, (bytes, bytearray)):
                        info_addrs = info_addrs.decode('utf-8', errors='ignore')

            # fire-and-forget — do not block return
            try:
                threading.Thread(
                    target=lambda: get_session().post(
                        url_newbie, headers=hdr,
                        data=enc_aes(blackboxprotobuf.encode_message(
                            {'1': int(account_id), '2': 2, '3': 3}, typedef_newbie)),
                        verify=False, timeout=HTTP_TIMEOUT
                    ),
                    daemon=True
                ).start()
            except Exception:
                pass

            nick_str = nick.decode('utf-8', errors='ignore')
            acc = {
                "uid":                 str(uid),
                "password":            str(password),
                "name":                nick_str,
                "nickname":            nick_str,
                "account_id":          str(account_id),
                "open_id":             open_id,
                "access_token":        access_token,
                "jwt_token":           jwt_token,
                "token":               jwt_token,
                "region":              "GHOST" if is_ghost else region,
                "server_url":          server_url,
                "account_ip":          account_ip,
                "functional_addrs":    func_addrs,
                "informational_addrs": info_addrs,
                "server_time":         server_time,
                "aes_ak":              aes_ak.hex() if isinstance(aes_ak, (bytes, bytearray)) else aes_ak,
                "iv_i":                iv_i.hex() if isinstance(iv_i, (bytes, bytearray)) else iv_i,
                "level":               2 if active_mode and gl_ok else 1,
                "exp":                 48 if active_mode and gl_ok else 0,
                "likes":               0,
                "status":              "registered",
                "get_login":           "ok" if gl_ok else "skip",
                "game_version":        GAME_VERSION,
                "thread_id":           worker_id,
            }
            return acc

        except requests.exceptions.Timeout:
            time.sleep(FAIL_WAIT)
        except Exception:
            time.sleep(FAIL_WAIT)

    return None


# ─────────────────────────────────────────────────────────────────────────────
#  PUBLIC API — AccountGenerator (PARALLEL)
# ─────────────────────────────────────────────────────────────────────────────
class AccountGenerator:
    """
    Ultra-fast parallel generator.
    All `count` accounts are generated simultaneously via ThreadPoolExecutor.
    Failed slots keep auto-retrying until all `count` accounts succeed (with safety limits).
    """

    @staticmethod
    def generate_batch(count=4, region="BD", prefix="ᴍᴀᴛʀɪx",
                       active_mode=True, callback=None, **_ignored):
        CONFIG["nick_prefix"] = (prefix or "ᴍᴀᴛʀɪx")[:8]
        region_str = str(region or "BD").upper()
        is_ghost = (region_str == "GHOST")
        if is_ghost:
            region_str = "BR"

        count = int(count)
        t_start = time.time()

        def _cb(msg):
            if callback:
                with CALLBACK_LOCK:
                    try:
                        callback(msg)
                    except Exception:
                        pass

        _cb(f"[GEN] Launching {count} parallel workers (region: {region_str})...")

        # Pre-warm TLS
        prewarm_session()

        # Unique IPs per worker
        ips = pick_unique_ips(region_str, count)

        accounts = [None] * count

        def _do_slot(idx):
            acc = register_one(idx + 1, region_str,
                               is_ghost=is_ghost,
                               active_mode=bool(active_mode),
                               account_ip=ips[idx])
            return idx, acc

        # First wave — full parallel
        with ThreadPoolExecutor(max_workers=max(1, count)) as ex:
            futures = [ex.submit(_do_slot, i) for i in range(count)]
            for fut in as_completed(futures):
                try:
                    idx, acc = fut.result()
                except Exception:
                    continue
                if acc:
                    accounts[idx] = acc
                    _cb(f"[GEN] Account {idx+1}/{count} generated "
                        f"(UID: {acc['uid']}, ID: {acc['account_id']})")
                else:
                    _cb(f"[GEN] Account {idx+1}/{count} failed — will retry")

        # Keep retrying until all accounts succeed (or safety limit hit)
        missing = [i for i, a in enumerate(accounts) if a is None]
        retry_round = 0
        MAX_BATCH_ROUNDS = 50          # safety: prevent infinite hang
        MAX_TOTAL_SECONDS = 180        # safety: 3 minutes hard stop

        while missing and retry_round < MAX_BATCH_ROUNDS:
            if time.time() - t_start > MAX_TOTAL_SECONDS:
                _cb(f"[GEN] Safety timeout reached ({MAX_TOTAL_SECONDS}s). Stopping retries.")
                break

            retry_round += 1
            _cb(f"[GEN] Retry round {retry_round}: {len(missing)} account(s) still needed...")
            time.sleep(0.5 + min(retry_round * 0.15, 2.0))  # gentle backoff

            # refresh IPs for remaining slots occasionally
            if retry_round % 3 == 0:
                new_ips = pick_unique_ips(region_str, len(missing))
                for j, idx in enumerate(missing):
                    ips[idx] = new_ips[j]

            with ThreadPoolExecutor(max_workers=max(1, len(missing))) as ex:
                futures = {ex.submit(_do_slot, i): i for i in missing}
                for fut in as_completed(futures):
                    try:
                        idx, acc = fut.result()
                    except Exception:
                        continue
                    if acc:
                        accounts[idx] = acc
                        _cb(f"[GEN] Account {idx+1}/{count} generated "
                            f"(UID: {acc['uid']}, ID: {acc['account_id']})")
            missing = [i for i, a in enumerate(accounts) if a is None]

        # Compact — drop None slots
        final_accounts = [a for a in accounts if a is not None]
        elapsed = time.time() - t_start

        if len(final_accounts) >= count:
            _cb(f"[GEN] Batch complete: {len(final_accounts)}/{count} generated "
                f"in {elapsed:.1f}s (all success)")
        else:
            _cb(f"[GEN] Batch finished with partial success: {len(final_accounts)}/{count} "
                f"generated in {elapsed:.1f}s after {retry_round} rounds")

        return final_accounts


# ─────────────────────────────────────────────────────────────────────────────
#  PUBLIC API — build_login_and_data_payloads
# ─────────────────────────────────────────────────────────────────────────────
def build_login_and_data_payloads(access_token, open_id, platform, version,
                                  lang_code="en", region="BD",
                                  client_ip=None, device_id=None):
    if blackboxprotobuf is None:
        return b"", b""

    version_str = version if isinstance(version, str) else GAME_VERSION

    major_meta = _build_login_meta(
        open_id, access_token, region,
        for_get_login=False,
        account_ip=client_ip,
        game_version=version_str,
    )
    login_meta = _build_login_meta(
        open_id, access_token, region,
        for_get_login=True,
        account_ip=client_ip,
        game_version=version_str,
    )

    major_payload = enc_aes(blackboxprotobuf.encode_message(major_meta, typedef_login))
    login_payload = enc_aes(blackboxprotobuf.encode_message(login_meta, typedef_login))
    return major_payload, login_payload


# ─── MATRIX SYSTEM BRIDGE ────────────────────────────────────────────────────
# Names app.py expects that this engine does not provide itself.
AccountGenerator.last_error = ""


class Config:
    RELEASE_VER = RELEASE_VER
    GAME_VERSION = GAME_VERSION
    GAME_VERSION_CODE = APP_VERSION_CODE


def fetch_version_config(region="BD", session=None):
    rel, cv, url = RELEASE_VER, GAME_VERSION, "https://loginbp.ppmainecoonghj.com/"
    try:
        r = requests.get(
            "https://version.ggwhitehawk.com/live/ver.php?version=" + GAME_VERSION +
            "&lang=hi&device=android&channel=android&appstore=googleplay"
            "&region=BD&whitelist_version=1.3.0&whitelist_sp_version=1.0.0", timeout=8)
        d = r.json()
        rel = d.get("latest_release_version") or rel
        cv = d.get("remote_version") or cv
        url = d.get("server_url") or url
    except Exception:
        pass
    return rel, cv, url, "", ""


# This engine has no proxy rotation or rate-limit cooldown.
def get_cooldown_info():
    return 0, ""


def get_cooldown_status():
    return {"cooling_down": False, "remaining": 0, "strikes": 0, "proxies": 0}


def get_proxy_count():
    return 0


def get_proxies_text():
    return ""


def save_proxies_text(text):
    raise RuntimeError("Proxies are not supported by this engine")
