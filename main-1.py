import discord
from discord import app_commands
from discord.ui import View, Button
import random
import time
import json
import os
from dotenv import load_dotenv
import requests
import threading
import asyncio
import traceback
import atexit
from flask import Flask, redirect, request, session, jsonify
from discord.ext import tasks
import redis

load_dotenv()

# 기존 하드코딩된 주소 대신 환경변수에서 불러오도록 수정
REDIS_URL = os.environ.get("REDIS_URL")
r = redis.Redis.from_url(REDIS_URL, decode_responses=True)

# 🔗 [웹훅 설정] 알림을 받을 디스코드 채널의 웹훅 URL을 입력하세요
WEBHOOK_URL = os.environ.get("WEBHOOK_URL")

def send_warning_webhook(title, description, error_details=None, color=discord.Color.gold()):
    """🟡 기능 오류 및 점검 필요 시 노란불 웹훅을 전송하고, 상세 오류는 개발자 DM으로 전송하는 함수"""
    if not WEBHOOK_URL:
        return
    
    # 1. 채널(웹훅)에는 깔끔한 경고 메시지만 전송
    try:
        webhook = discord.SyncWebhook.from_url(WEBHOOK_URL)
        embed = discord.Embed(
            title=title,
            description=description,
            color=color, # 노란색
            timestamp=discord.utils.utcnow()
        )
        embed.set_footer(text="TOKI Bot 긴급 모니터링 시스템")
        
        webhook.send(
            embed=embed,
            username="Bot Status",
            avatar_url=client.user.display_avatar.url if client.user else None
        )
    except Exception as e:
        print(f"경고 웹훅 전송 실패: {e}")

    # 2. 상세 오류 내용(Traceback 등)이 있다면 개발자 개인 DM으로 전송
    if error_details:
        DEVELOPER_ID = int(os.environ.get("DEVELOPER_ID", 833473620466204672))
        
        async def send_dm_error():
            try:
                owner = await client.fetch_user(DEVELOPER_ID)
                if owner:
                    safe_error = str(error_details)[:1500]  # 글자수 제한 방지
                    embed_detail = discord.Embed(
                        title=f"🚨 [Detailed Error] {title}",
                        description=f"```py\n{safe_error}\n```",
                        color=discord.Color.red(),
                        timestamp=discord.utils.utcnow()
                    )
                    embed_detail.set_footer(text="TOKI Bot 긴급 모니터링 시스템 (디버그 DM)")
                    await owner.send(embed=embed_detail)
            except Exception as dm_e:
                print(f"상세 에러 DM 전송 실패: {dm_e}")

        # 비동기로 DM 전송 함수 실행
        client.loop.create_task(send_dm_error())

# 📝 모더레이션 로그 기록 함수 (파일 상단 적절한 곳에 배치)
async def send_mod_log(guild, title, description, color=discord.Color.red()):
    guild_id = str(guild.id)
    gcfg = guild_config.get(guild_id, {})
    log_channel_id = gcfg.get("log_channel_id")
    
    log_channel = None
    if log_channel_id:
        log_channel = guild.get_channel(int(log_channel_id))
    
    if not log_channel:
        log_channel = discord.utils.get(guild.text_channels, name="mod-log")
        
    if log_channel:
        embed = discord.Embed(title=title, description=description, color=color, timestamp=discord.utils.utcnow())
        await log_channel.send(embed=embed)

async def send_voice_log(guild, title, description, color=discord.Color.blurple()):
    guild_id = str(guild.id)
    gcfg = guild_config.get(guild_id, {})
    voice_channel_id = gcfg.get("voice_log_channel_id") or gcfg.get("mod_log_channel_id") or gcfg.get("log_channel_id")
    
    log_channel = None
    if voice_channel_id:
        log_channel = guild.get_channel(int(voice_channel_id))
    
    if not log_channel:
        log_channel = discord.utils.get(guild.text_channels, name="voice-log") or discord.utils.get(guild.text_channels, name="mod-log")
        
    if log_channel:
        embed = discord.Embed(title=title, description=description, color=color, timestamp=discord.utils.utcnow())
        await log_channel.send(embed=embed)

async def send_spam_log(guild, title, description, color=discord.Color.red()):
    guild_id = str(guild.id)
    gcfg = guild_config.get(guild_id, {})
    spam_channel_id = gcfg.get("spam_log_channel_id") or gcfg.get("mod_log_channel_id") or gcfg.get("log_channel_id")
    
    log_channel = None
    if spam_channel_id:
        log_channel = guild.get_channel(int(spam_channel_id))
    
    if not log_channel:
        log_channel = discord.utils.get(guild.text_channels, name="spam-log") or discord.utils.get(guild.text_channels, name="mod-log")
        
    if log_channel:
        embed = discord.Embed(title=title, description=description, color=color, timestamp=discord.utils.utcnow())
        await log_channel.send(embed=embed)

async def send_chat_log(guild, title, description, color=discord.Color.light_grey()):
    guild_id = str(guild.id)
    # 최신 설정 동기화
    gcfg = load_guild_config().get(guild_id, {})
    chat_channel_id = gcfg.get("chat_log_channel_id") or gcfg.get("log_channel_id")
    
    log_channel = None
    if chat_channel_id:
        log_channel = guild.get_channel(int(chat_channel_id))
    
    if not log_channel:
        log_channel = discord.utils.get(guild.text_channels, name="chat-log") or discord.utils.get(guild.text_channels, name="mod-log")
        
    if log_channel:
        embed = discord.Embed(title=title, description=description, color=color, timestamp=discord.utils.utcnow())
        await log_channel.send(embed=embed)

# ==================== 1. 플라스크(웹 서버) 및 OAuth2 설정 ====================
app = Flask(__name__)
FLASK_SECRET_KEY = os.environ.get("FLASK_SECRET_KEY") # 세션 암호화 키

# 🔑 디스코드 개발자 포털에서 발급받은 정보 입력
CLIENT_ID = os.environ.get("DISCORD_CLIENT_ID")
CLIENT_SECRET = os.environ.get("DISCORD_CLIENT_SECRET") # 개발자 포털에서 발급받은 Client Secret 입력
REDIRECT_URI = os.environ.get("REDIRECT_URI")


# ==================== 2. 데이터 관리 함수 ====================
def load_data():
    try:
        # Redis에서 유저 데이터 가져오기
        raw_data = r.get("user_data")
        if raw_data:
            data = json.loads(raw_data)
            return {str(k): v for k, v in data.items()}
    except Exception as e:
        print(f"Redis load error: {e}")
    return {}

def save_data():
    try:
        # Redis에 현재 유저 데이터 저장하기
        r.set("user_data", json.dumps(user_data, ensure_ascii=False))
        
        r.expire("user_data", 2592000)

    except Exception as e:
        print(f"Redis save error: {e}")

user_data = load_data()
cooldowns = {}

# 가상 주식 시장 데이터
STOCK_MARKET = {
    "TOKI": {"price": 100, "category": "스타터종목"},
    "삼성전자": {"price": 72000, "category": "반도체/IT"},
    "SK하이닉스": {"price": 175000, "category": "반도체/IT"},
    "LG에너지솔루션": {"price": 380000, "category": "2차전지"},
    "삼성바이오로직스": {"price": 850000, "category": "바이오"},
    "현대차": {"price": 240000, "category": "자동차"},
    "기아": {"price": 120000, "category": "자동차"},
    "POSCO홀딩스": {"price": 350000, "category": "철강/소재"},
    "NAVER": {"price": 190000, "category": "플랫폼/IT"},
    "카카오": {"price": 48000, "category": "플랫폼/IT"},
    "셀트리온": {"price": 180000, "category": "바이오"},
    "KB금융": {"price": 75000, "category": "금융"},
    "신한지주": {"price": 52000, "category": "금융"},
    "크래프톤": {"price": 280000, "category": "게임"},
    "에코프로비엠": {"price": 190000, "category": "2차전지"},
    "에코프로": {"price": 110000, "category": "2차전지"},
    "엔씨소프트": {"price": 195000, "category": "게임"},
    "넷마블": {"price": 62000, "category": "게임"},
    "시프트업": {"price": 55000, "category": "게임"},
    "하이브": {"price": 210000, "category": "엔터/미디어"},
    "SM": {"price": 85000, "category": "엔터/미디어"},
    "JYP Ent.": {"price": 67000, "category": "엔터/미디어"},
    "LG전자": {"price": 98000, "category": "가전/IT"},
    "한화에어로스페이스": {"price": 290000, "category": "방산/우주"},
    "KODEX 200": {"price": 36000, "category": "ETF/지수"},
    "KODEX 코스닥150": {"price": 10500, "category": "ETF/지수"}
}

NEWS_POOL = [
    # 🚀 [대형 호재] 💥 변동 폭: +5% ~ +15%
    {"text": "🚀 [속보] TOKI 테크, 해외 글로벌 기업과 1조 원 규모 대형 계약 체결!", "effect": (0.05, 0.15)},
    {"text": "💥 [특종] '이건 미쳤다!' 신기술 특허 출원 소식에 투자자들 광분!", "effect": (0.06, 0.14)},
    {"text": "🔥 [속보] 정부 차세대 핵심 육성 산업으로 지정... 엄청난 지원금 투입 예정!", "effect": (0.05, 0.12)},
    {"text": "📈 [특종] 글로벌 1위 기업의 기습 인수합병(M&A) 타진 소식에 주가 폭발!", "effect": (0.08, 0.15)},

    # ☀️ [일반 호재] 📈 변동 폭: +1% ~ +5%
    {"text": "📈 [호재] TOKI 테크, 지난 분기 실적 발표... 시장 예상치 대폭 상회!", "effect": (0.01, 0.05)},
    {"text": "✨ [호재] 유명 주식 유튜버 '지금 이 종목 안 사면 후회한다' 강력 추천!", "effect": (0.01, 0.04)},
    {"text": "👍 [호재] 기관 및 외국인 투자자들의 매수세가 끊임없이 유입되는 중!", "effect": (0.02, 0.05)},
    {"text": "🌟 [호재] 신제품 출시 첫날 완판 기록! 이용자들의 극찬 세례!", "effect": (0.015, 0.045)},
    {"text": "💡 [호재] 업계 관계자 '올해 최고 상승세 기대되는 핵심 라이징 스타'", "effect": (0.01, 0.035)},
    {"text": "🎉 [호재] 주주 가치 제고를 위한 대규모 자사주 매입 및 소각 결정!", "effect": (0.02, 0.05)},

    # 🌤️ [소형 호재/소소한 소식] 📊 변동 폭: +0.1% ~ +2%
    {"text": "📰 [소식] 개발진의 밤샘 개발로 서비스 안정성 대폭 개선!", "effect": (0.001, 0.02)},
    {"text": "💬 [소식] 디스코드 커뮤니티 활성화로 유저층이 한층 더 두터워졌습니다.", "effect": (0.005, 0.015)},
    {"text": "☕ [소식] 대표가 직원을 위해 최고급 커피 머신을 설치했다는 소소한 뉴스.", "effect": (0.001, 0.01)},

    # ☁️ [중립 / 눈치싸움] ⚖️ 변동 폭: -1.5% ~ +1.5%
    {"text": "📰 [중립] 글로벌 금리 동결 발표... 시장은 방향성을 탐색하며 횡보 중.", "effect": (-0.015, 0.015)},
    {"text": "🔍 [중립] 옵션 만기일을 맞아 매수와 매도의 치열한 눈치싸움 지속.", "effect": (-0.01, 0.01)},
    {"text": "💤 [중립] 특별한 악재도 호재도 없는 평온하고 조용한 시장 분위기.", "effect": (-0.005, 0.005)},
    {"text": "☕ [중립] 투자자들이 점심시간을 맞아 쉬어가는 타임... 거래량 소폭 감소.", "effect": (-0.01, 0.01)},

    # 🌧️ [일반 악재] 📉 변동 폭: -1% ~ -5%
    {"text": "📉 [악재] 갑작스러운 서버 오류 발생으로 유저 불만 폭발...", "effect": (-0.05, -0.01)},
    {"text": "⚠️ [악재] 정부의 가상 자산 및 금융 규제 강화 발표로 매도세 급증!", "effect": (-0.045, -0.015)},
    {"text": "💦 [악재] 주요 주주들의 이익 실현 물량이 쏟아지며 주가 하락세.", "effect": (-0.04, -0.01)},
    {"text": "⛈️ [악재] 경기 침체 우려 심화로 투자 심리가 급격히 얼어붙는 중...", "effect": (-0.035, -0.01)},
    {"text": "💸 [악재] 라이벌 기업의 파격적인 신제품 출시로 경쟁력 약화 우려.", "effect": (-0.03, -0.01)},

    # 💀 [대형 악재] 💣 변동 폭: -5% ~ -15%
    {"text": "💣 [특종] 핵심 개발진의 전격 사퇴 파문... 주가 벼랑 끝 폭락!", "effect": (-0.15, -0.05)},
    {"text": "🚨 [속보] 대규모 보안 뚫렸다?! 데이터 유출 루머에 투매 물량 쏟아지는 중!", "effect": (-0.14, -0.06)},
    {"text": "☠️ [속보] 대표이사의 횡령 혐의 입건 소식에 시장 패닉 빠져...", "effect": (-0.15, -0.08)},
    {"text": "🩸 [비보] 글로벌 거대 공매도 세력의 기습 공격! 차트 비명 지르는 중!", "effect": (-0.13, -0.05)}
]

# 뉴스를 기억할 변수
current_news = "아직 들어온 시장 뉴스가 없습니다."

# 실제 주식 시장처럼 가격과 등락률을 갱신하는 함수
def update_stock_market():
    print("[디버그] 누군가 주가 갱신 함수를 실행했습니다!")
    global current_news
    selected_news = random.choice(NEWS_POOL)
    current_news = selected_news["text"]

    for name, info in STOCK_MARKET.items():
        old_price = info["price"]
        
        # 1. 뉴스의 영향을 받지 않고, 종목마다 완전히 독립적인 일상 변동 (-12% ~ +12%)
        individual_fluctuation = random.uniform(-0.12, 0.12)

        # 2. 🎲 돌발 시장 이벤트 (각 종목마다 개별적으로 확률 판정)
        # 어떤 종목은 대폭락(-30%), 어떤 종목은 대폭등(+30%), 나머지는 평범하게 움직입니다.
        event_chance = random.random()
        if event_chance < 0.05:  # 5% 확률로 개별 종목 대폭락
            sudden_event = random.uniform(-0.35, -0.20)
        elif event_chance < 0.10: # 5% 확률로 개별 종목 대폭등
            sudden_event = random.uniform(0.20, 0.35)
        else:
            sudden_event = 0.0

        # 최종 변동률 = 개별 변동 + 돌발 이벤트 (뉴스는 표면적인 분위기만 담당)
        fluctuation = individual_fluctuation + sudden_event
       
        new_price = int(old_price * (1 + fluctuation))
        
        # 최소 가격 방어 (TOKI는 50크레딧, 나머지는 1000크레딧)
        min_price = 50 if name == "TOKI" else 1000
        new_price = max(min_price, new_price)
        
        # 등락률(%) 계산
        rate = ((new_price - old_price) / old_price) * 100
        
        # 딕셔너리에 최신 가격과 등락률 저장
        STOCK_MARKET[name]["price"] = new_price
        STOCK_MARKET[name]["rate"] = round(rate, 2)

    # 확장된 초성 퀴즈 데이터베이스
QUIZ_WORDS = [
    # --- 음식 / 간식 ---
    {"word": "사과", "chosung": "ㅅㄱ"},
    {"word": "바나나", "chosung": "ㅂㄴㄴ"},
    {"word": "햄버거", "chosung": "ㅎㅂㄱ"},
    {"word": "냉장고", "chosung": "ㄴㅈㄱ"},
    {"word": "짜장면", "chosung": "ㅉㅈㅁ"},
    {"word": "떡볶이", "chosung": "ㄸㅂㅇ"},
    {"word": "김치볶음밥", "chosung": "ㄱㅊㅂㅇㅂ"},
    {"word": "치킨", "chosung": "ㅊㅋ"},
    {"word": "삼겹살", "chosung": "ㅅㄱㅅ"},
    {"word": "아이스크림", "chosung": "ㅇㅇㅅㅋㄹㅁ"},
    {"word": "마라탕", "chosung": "ㅁㄹㅌ"},
    {"word": "피자", "chosung": "ㅍㅈ"},
    {"word": "제육볶음", "chosung": "ㅈㅇㅂㅇ"},
    {"word": "닭갈비", "chosung": "ㄷㄱㅂ"},
    {"word": "붕어빵", "chosung": "ㅂㅇㅃ"},

    # --- 전자기기 / 사물 ---
    {"word": "컴퓨터", "chosung": "ㅋㅍㅌ"},
    {"word": "스마트폰", "chosung": "ㅅㅁㅌㅍ"},
    {"word": "노트북", "chosung": "ㄴㅌㅂ"},
    {"word": "키보드", "chosung": "ㅋㅂㄷ"},
    {"word": "마우스", "chosung": "ㅁㅇㅅ"},
    {"word": "이어폰", "chosung": "ㅇㅇㅍ"},
    {"word": "청소기", "chosung": "ㅊㅅㄱ"},
    {"word": "선풍기", "chosung": "ㅅㅍㄱ"},
    {"word": "드라이기", "chosung": "ㄷㄹㅇㄱ"},
    {"word": "자전거", "chosung": "ㅈㅈㄱ"},

    # --- 동물 ---
    {"word": "고양이", "chosung": "ㄱㅇㅇ"},
    {"word": "강아지", "chosung": "ㄱㅇㅈ"},
    {"word": "코끼리", "chosung": "ㅋㄲㄹ"},
    {"word": "사자", "chosung": "ㅅㅈ"},
    {"word": "호랑이", "chosung": "ㅎㄹㅇ"},
    {"word": "판다", "chosung": "ㅍㄷ"},
    {"word": "햄스터", "chosung": "ㅎㅁㅅㅌ"},
    {"word": "다람쥐", "chosung": "ㄷㄹㅈ"},
    {"word": "원숭이", "chosung": "ㅇㅅㅇ"},
    {"word": "펭귄", "chosung": "ㅍㄱ"},

    # --- 게임 / IT / 디스코드 관련 ---
    {"word": "디스코드", "chosung": "ㄷㅅㅋㄷ"},
    {"word": "롤토체스", "chosung": "ㄹㅌㅊㅅ"},
    {"word": "리그오브레전드", "chosung": "ㄹㄱㅇㅂㄹㅈㄷ"},
    {"word": "마인크래프트", "chosung": "ㅁㅇㅋㄹㅍㅌ"},
    {"word": "배틀그라운드", "chosung": "ㅂㅌㄱㄹㅇㄷ"},
    {"word": "오버워치", "chosung": "ㅇㅂㅇㅊ"},
    {"word": "메이플스토리", "chosung": "ㅁㅇㅍㅅㅌㄹ"},
    {"word": "발로란트", "chosung": "ㅂㄹㄹㅌ"},
    {"word": "프로그래밍", "chosung": "ㅍㄹㄱㄹㅁ"},
    {"word": "알고리즘", "chosung": "ㅇㄱㄹㅈ"},

    # --- 장소 / 사물 ---
    {"word": "도서관", "chosung": "ㄷㅅㄱ"},
    {"word": "편의점", "chosung": "ㅍㅇㅈ"},
    {"word": "영화관", "chosung": "ㅇㅎㄱ"},
    {"word": "지하철", "chosung": "ㅈㅎㅊ"},
    {"word": "경찰서", "chosung": "ㄱㅊㅅ"},
    {"word": "소방서", "chosung": "ㅅㅂㅅ"},
    {"word": "우체국", "chosung": "ㅇㅊㄱ"},
    {"word": "미술관", "chosung": "ㅁㅅㄱ"}
]

active_quizzes = {}

def get_user(guild_id, user_id):
    """서버 ID와 유저 ID를 조합하여 해당 서버만의 유저 데이터를 가져옵니다."""
    g_id = str(guild_id)
    uid = str(user_id)

    if g_id not in user_data:
        user_data[g_id] = {}
    
    if uid not in user_data[g_id]:
        user_data[g_id][uid] = {
            "points": 1000,
            "level": 0,
            "items": {"기본 장비": {"level": 0}},
            "equipped": "기본 장비",
            "stocks": {},
            "is_premium": False,
            "last_checkin": "",
            "last_box": ""
        }
        save_data()
    return user_data[g_id][uid]

    user = user_data[g_id][uid]
    if "items" not in user:
        old_name = user.get("item_name", "기본 장비")
        old_level = user.get("level", 0)
        user["items"] = {old_name: {"level": old_level}}
        user["equipped"] = old_name
    
    return user

def safe_get_overwrites(channel, guild):
    """스레드(Thread) 객체일 경우 overwrites가 없으므로 안전하게 빈 딕셔너리나 예외 처리를 합니다."""
    if isinstance(channel, discord.Thread):
        return None
    try:
        return channel.overwrites_for(guild.default_role)
    except AttributeError:
        return None

# 📌 도배 기록을 Redis에 저장하는 함수
def add_spam_record(user_id, guild_name, reason):
    key = f"spam_record:{user_id}"
    raw = r.get(key)
    records = json.loads(raw) if raw else []
    records.append({
        "guild": guild_name,
        "reason": reason,
        "time": time.time()
    })
    r.set(key, json.dumps(records, ensure_ascii=False))

def check_user_premium(member):
    if not member:
        return False
    
    MAIN_GUILD_ID = int(os.environ.get("MAIN_GUILD_ID", 1565015387467419708))
    
    main_guild = client.get_guild(MAIN_GUILD_ID)
    if main_guild:
        main_member = main_guild.get_member(member.id)
        if main_member:
            if any(role.name == "PREMIUM-user" for role in main_member.roles):
                return True
                
    for guild in client.guilds:
        m = guild.get_member(member.id)
        if m and any(role.name == "PREMIUM-user" for role in m.roles):
            return True
            
    return False

def check_server_owner_premium(guild):
    """현재 서버의 주인(Owner)이 프리미엄인지 확인합니다."""
    if not guild or not guild.owner:
        return False
    
    # 서버 주인의 멤버 객체 가져오기
    owner_member = guild.get_member(guild.owner.id)
    if owner_member and check_user_premium(owner_member):
        return True
        
    # 데이터베이스(Redis) 상에서 서버 주인이 프리미엄인지 확인
    owner_data = get_user(guild.id, guild.owner.id)
    if owner_data.get("is_premium", False):
        return True
        
    return False

# ==================== 3. 명령어 설정 관리 ====================
CONFIG_FILE = "bot_config.json"

def load_bot_config():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            try:
                return json.load(f)
            except json.JSONDecodeError:
                pass
    # 기본 설정 (True: 켜져 있음, False: 꺼져 있음)
    default_config = {
        "dice": True,      # 주사위 명령어
        "enhance": True,   # 강화 명령어
        "clean": True      # 청소 명령어
    }
    save_bot_config(default_config)
    return default_config

def save_bot_config(config):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=4)

bot_config = load_bot_config()

# ==================== 3. 웹 서버: 서버별 명령어 제어 API / 홈페이지 / 디스코드 로그인 ====================
from urllib.parse import urlencode
from werkzeug.middleware.proxy_fix import ProxyFix
import secrets as _secrets

# Render 프록시 설정
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=REDIRECT_URI.startswith("https://"),
    PERMANENT_SESSION_LIFETIME=60 * 60 * 24 * 7,
)

ADMIN_IDS = {int(os.environ.get("DEVELOPER_ID", 833473620466204672))}
COMMAND_LABELS = {"dice": "주사위", "enhance": "강화", "clean": "청소", "pick": "골라", "help": "도움"}

GUILD_CFG_KEY = "guild_command_config"

def load_guild_config():
    try:
        raw = r.get(GUILD_CFG_KEY)
        if raw:
            return json.loads(raw)
    except Exception as e:
        print(f"서버별 명령어 설정 불러오기 오류: {e}")
    return {}

def save_guild_config():
    try:
        r.set(GUILD_CFG_KEY, json.dumps(guild_config, ensure_ascii=False))
    except Exception as e:
        print(f"서버별 명령어 설정 저장 오류: {e}")

guild_config = load_guild_config()

def cmd_enabled(message, key):
    if message.guild is None:
        return True
    return guild_config.get(str(message.guild.id), {}).get(key, True)

def _owned_guilds(uid):
    try:
        raw = r.get(f"owned_guilds:{uid}")
        return json.loads(raw) if raw else []
    except Exception:
        return []

def _bot_guild(gid):
    try:
        return client.get_guild(int(gid))
    except Exception:
        return None

def _invite_url(gid):
    q = urlencode({
        'client_id': CLIENT_ID, 'permissions': 8, 'integration_type': 0,
        'scope': 'applications.commands bot', 'guild_id': str(gid), 'disable_guild_select': 'true',
    })
    return f"https://discord.com/oauth2/authorize?{q}"

def manageable_guilds(uid):
    result = []
    seen = set()
    for g in _owned_guilds(uid):
        gid_str = str(g['id'])
        bg = _bot_guild(gid_str)
        icon = g.get('icon_url')
        if bg is not None and bg.icon:
            icon = bg.icon.replace(size=64).url
            
        # 🌟 [수정 완료] Redis 기록을 먼저 확인하여 딜레이 없이 즉시 '선택'으로 표시
        is_bot_in = bool(r.sismember("bot_joined_guilds", gid_str)) or (bg is not None)
        
        result.append({
            "id": gid_str,
            "name": bg.name if bg else g['name'],
            "icon_url": icon,
            "bot_in": is_bot_in,
            "invite_url": None if is_bot_in else _invite_url(gid_str),
        })
        seen.add(gid_str)

    if uid in ADMIN_IDS:
        try:
            for bg in list(client.guilds):
                bg_id_str = str(bg.id)
                if bg_id_str not in seen:
                    result.append({
                        "id": bg_id_str,
                        "name": bg.name,
                        "icon_url": bg.icon.replace(size=64).url if bg.icon else None,
                        "bot_in": True,
                        "invite_url": None,
                    })
        except Exception:
            pass
    return result

def can_manage(uid, gid):
    gid = str(gid)
    return any(g['id'] == gid and g['bot_in'] for g in manageable_guilds(uid))

def _no_store(resp):
    resp.headers["Cache-Control"] = "no-store"
    return resp

@app.route('/api/guilds')
def api_guilds():
    uid = session.get('user_id')
    if not uid:
        return jsonify({"error": "login_required"}), 401
    return _no_store(jsonify({"guilds": manageable_guilds(uid)}))

# ==================== 4. 웹사이트 HTML (약관 전문 100% 복원 + 모바일 최적화) ====================
HOME_HTML = r"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>TOKI - 서버 관리 &amp; 유틸리티 디스코드 봇</title>
<link href="https://fonts.googleapis.com/css2?family=Do+Hyeon&amp;family=Noto+Sans+KR:wght@400;500;700&amp;display=swap" rel="stylesheet">
<style>
body{margin:0;background:#0E1726;color:#EAF0F8;font-family:'Noto Sans KR',sans-serif}
a{color:inherit;text-decoration:none}
button{font-family:inherit;cursor:pointer}
.btn{transition:transform .15s ease, box-shadow .15s ease}
.btn:hover{transform:translate(-2px,-2px);box-shadow:6px 6px 0 #4DE1D2}
.card{transition:transform .2s ease}
.card:hover{transform:rotate(-1deg) translateY(-6px)}
@keyframes slide{from{transform:translateX(0)}to{transform:translateX(-50%)}}
.track{display:flex;width:max-content;animation:slide 30s linear infinite}

/* 이용약관 및 개인정보 처리방침 전문 스타일 */
.doc h1{font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:36px;margin:0 0 24px;line-height:1.2;border-bottom:1px solid rgba(255,255,255,0.1);padding-bottom:12px}
.doc h2{font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:24px;margin:32px 0 12px;color:#FFD23F}
.doc p,.doc li{font-size:15px;line-height:1.75;color:#C3CFE0}
.doc ul,.doc ol{padding-left:20px;margin-bottom:16px}
.doc li{margin-bottom:6px}
.doc strong{color:#EAF0F8}

/* 모바일 반응형 쿼리 */
@media (max-width:820px){
  header{padding:16px 20px !important;flex-wrap:wrap}
  .navlinks{display:none !important}
  .mob-nav{display:flex !important}
  .hero,.row2{flex-direction:column !important;padding:40px 20px !important;gap:36px !important}
  .grid{grid-template-columns:1fr !important}
  .grid>div{grid-column:auto !important;padding:20px !important}
  h1.big{font-size:48px !important;line-height:1.1 !important}
  .doc-container{padding:24px 12px !important}
  .doc-box{padding:24px 18px !important}
  .doc h1{font-size:26px !important}
  .doc h2{font-size:20px !important}
  section{padding-left:20px !important;padding-right:20px !important}
}

.tab{display:none}.tab.active{display:block}
[hidden]{display:none !important}
#user-profile-container:not([hidden]){display:flex}
.nav-btn{padding:8px 16px;font-weight:500;font-size:15px;border-radius:999px;border:2px solid transparent;background:none;color:#EAF0F8}
.nav-btn.on{font-weight:700;background:#FFD23F;color:#0E1726;border-color:#2C4266}
.mob-btn{padding:6px 12px;font-size:13px;font-weight:500;border-radius:8px;background:rgba(255,255,255,0.05);color:#A9B8CE;border:1px solid rgba(255,255,255,0.1);white-space:nowrap}
.mob-btn.on{background:#FFD23F;color:#0E1726;font-weight:700;border-color:#2C4266}
:focus-visible{outline:3px solid #4DE1D2;outline-offset:2px}
</style>
</head>
<body>
<div id="top" style="max-width:1440px;margin:0 auto;overflow:hidden">

<header style="display:flex;align-items:center;justify-content:space-between;padding:20px 56px;border-bottom:2px solid #2C4266;gap:16px">
<button onclick="switchTab('landing')" aria-label="TOKI 메인" style="background:none;border:0;font-family:'Do Hyeon',sans-serif;font-size:34px;color:#EAF0F8;padding:0">TOKI<span style="color:#FFD23F">.</span></button>

<nav class="navlinks" style="display:flex;gap:8px;font-weight:500;font-size:16px">
<button id="nav-landing" class="nav-btn" onclick="switchTab('landing')">메인</button>
<button id="nav-features" class="nav-btn" onclick="scrollToFeatures()">주요 기능</button>
<button id="nav-terms" class="nav-btn" onclick="switchTab('terms')">이용약관</button>
<button id="nav-privacy" class="nav-btn" onclick="switchTab('privacy')">개인정보 처리방침</button>
<button id="nav-panel" class="nav-btn" hidden onclick="switchTab('panel')">명령어 제어</button>
</nav>

<div style="display:flex;gap:10px;align-items:center">
<div id="login-container"><a href="/login" style="display:inline-flex;align-items:center;background:#5865F2;color:#fff;padding:10px 14px;font-weight:700;font-size:14px;border-radius:12px">로그인</a></div>
<div id="user-profile-container" hidden style="align-items:center;gap:8px;background:#16233A;border:2px solid #2C4266;border-radius:999px;padding:4px 6px">
<img id="user-avatar" src="" alt="" width="28" height="28" style="width:28px;height:28px;border-radius:50%;object-fit:cover;background:#4DE1D2">
<span id="user-name" style="font-weight:700;font-size:13px;max-width:100px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">유저명</span>
<a href="/logout" style="color:#A9B8CE;font-size:12px;padding:4px 6px">로그아웃</a>
</div>
<a class="btn" href="https://discord.com/oauth2/authorize?client_id=1562120414518452254&amp;permissions=8&amp;integration_type=0&amp;scope=applications.commands+bot" style="background:#FFD23F;color:#0E1726;padding:10px 18px;font-weight:700;font-size:14px;border-radius:999px">초대하기</a>
</div>

<!-- 📱 모바일 전용 상단 네비게이션 바 -->
<div class="mob-nav" style="display:none;width:100%;gap:6px;overflow-x:auto;padding-top:10px;border-top:1px solid rgba(255,255,255,0.08);margin-top:8px">
<button id="mob-nav-landing" class="mob-btn" onclick="switchTab('landing')">메인</button>
<button id="mob-nav-features" class="mob-btn" onclick="scrollToFeatures()">기능</button>
<button id="mob-nav-terms" class="mob-btn" onclick="switchTab('terms')">이용약관</button>
<button id="mob-nav-privacy" class="mob-btn" onclick="switchTab('privacy')">개인정보</button>
<button id="mob-nav-panel" class="mob-btn" hidden onclick="switchTab('panel')">명령어제어</button>
</div>
</header>

<div id="tab-landing" class="tab active">
<section class="hero" style="display:flex;align-items:center;gap:64px;padding:80px 56px 72px">
<div style="flex:1.2">
<p style="margin:0 0 16px;font-weight:700;font-size:14px;letter-spacing:.08em;color:#FFD23F">DISCORD BOT · 서버 관리 · 유틸리티</p>
<h1 class="big" style="margin:0;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:80px;line-height:1.05">서버 관리,<br>명령어 <span style="background:#FFD23F;padding:0 12px;border-radius:12px;display:inline-block;transform:rotate(-2deg);color:#0E1726">한 줄</span>이면<br>끝나요</h1>
<p style="margin:24px 0 0;font-size:17px;line-height:1.7;max-width:520px;color:#A9B8CE">청소, 뮤트, 경고, 채널 잠금부터 투표와 티켓, 인증, 출퇴근 기록까지. 운영진이 매일 쓰는 도구를 TOKI 하나에 모았어요.</p>
<div style="display:flex;gap:14px;margin-top:32px;flex-wrap:wrap">
<a class="btn" href="https://discord.com/oauth2/authorize?client_id=1562120414518452254&amp;permissions=8&amp;integration_type=0&amp;scope=applications.commands+bot" style="background:#FFD23F;border:2px solid #2C4266;padding:14px 24px;font-weight:700;font-size:16px;border-radius:14px;color:#0E1726">내 서버에 추가하기</a>
<button class="btn" onclick="scrollToFeatures()" style="background:none;border:2px solid #2C4266;padding:14px 24px;font-weight:700;font-size:16px;border-radius:14px;color:#EAF0F8">명령어 보기</button>
</div>
</div>
<div style="flex:1;display:flex;justify-content:center">
<div class="card" style="background:#16233A;border:2px solid #2C4266;border-radius:20px;box-shadow:8px 8px 0 #FFD23F;padding:24px;width:100%;max-width:440px;box-sizing:border-box">
<div style="display:flex;gap:12px;align-items:flex-start"><div style="width:36px;height:36px;border-radius:50%;background:#4DE1D2;border:2px solid #2C4266;flex:none"></div>
<div><div style="font-weight:700;font-size:14px">운영진 <span style="font-weight:400;color:#8FA1BD;font-size:12px">방금 전</span></div><div style="font-size:15px;margin-top:4px"><span style="background:#9AA8FF;padding:2px 6px;border-radius:4px;font-family:monospace;color:#0E1726">&amp;/뮤트</span> @도배러 10분 도배</div></div></div>
<div style="display:flex;gap:12px;align-items:flex-start;margin-top:18px"><div style="width:36px;height:36px;border-radius:50%;background:#FFD23F;color:#0E1726;font-family:'Do Hyeon',sans-serif;font-size:16px;display:flex;align-items:center;justify-content:center;flex:none">T</div>
<div style="flex:1"><div style="font-weight:700;font-size:14px">TOKI <span style="background:#5865F2;color:#fff;font-size:10px;padding:2px 5px;border-radius:4px;margin-left:4px">BOT</span></div>
<div style="border-left:4px solid #FFD23F;background:#0B1220;padding:10px 12px;margin-top:6px;border-radius:0 8px 8px 0;font-size:14px;line-height:1.5">@도배러 님이 <b>10분</b> 동안 타임아웃 처리되었습니다.<br/><span style="font-size:12px;color:#8FA1BD">사유: 도배 · mod-log에 기록됨</span></div></div></div>
</div></div>
</section>

<section style="background:#070D18;color:#FFD23F;padding:14px 0;overflow:hidden">
<div class="track" style="font-family:monospace;font-size:18px;white-space:nowrap"><div style="display:flex;gap:36px;padding-right:36px"><span>&amp;/청소</span><span>&amp;/뮤트</span><span>&amp;/경고</span><span>&amp;/잠금</span><span>&amp;/투표</span><span>&amp;/서버정보</span><span>&amp;/유저정보</span><span>&amp;/인증</span><span>&amp;/티켓패널</span><span>&amp;/출근</span></div><div style="display:flex;gap:36px;padding-right:36px"><span>&amp;/청소</span><span>&amp;/뮤트</span><span>&amp;/경고</span><span>&amp;/잠금</span><span>&amp;/투표</span><span>&amp;/서버정보</span><span>&amp;/유저정보</span><span>&amp;/인증</span><span>&amp;/티켓패널</span><span>&amp;/출근</span></div></div>
</section>

<section id="features-section" style="padding:72px 56px 40px">
<h2 style="margin:0 0 12px;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:48px;line-height:1.1">운영에 필요한 명령어</h2>
<p style="margin:0 0 36px;font-size:16px;color:#A9B8CE;max-width:560px;line-height:1.6">접두사는 &amp;/ 하나. 외울 건 이것뿐이에요.</p>
<div class="grid" style="display:grid;grid-template-columns:repeat(6,1fr);gap:16px">
<div class="card" style="grid-column:span 3;background:#FFD23F;border:2px solid #2C4266;border-radius:18px;padding:24px;color:#0E1726"><h3 style="margin:0 0 12px;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:28px">모더레이션 &amp; 서버 관리</h3><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/청소 [개수]</b> <span style="color:#1B2536">메시지 일괄 삭제</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/뮤트 · &amp;/강퇴 · &amp;/차단</b> <span style="color:#1B2536">멤버 제재</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/경고 · &amp;/경고확인</b> <span style="color:#1B2536">경고 누적 관리</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/잠금 · &amp;/잠금해제</b> <span style="color:#1B2536">채널 채팅 통제</span></div></div>
<div class="card" style="grid-column:span 3;background:#4DE1D2;border:2px solid #2C4266;border-radius:18px;padding:24px;color:#0E1726"><h3 style="margin:0 0 12px;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:28px">유틸리티 &amp; 투표</h3><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/서버정보</b> <span style="color:#1B2536">서버 상세 정보</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/유저정보 [@유저]</b> <span style="color:#1B2536">프로필과 역할 확인</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/투표 [내용]</b> <span style="color:#1B2536">찬반 투표 생성</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/투표종료 [링크]</b> <span style="color:#1B2536">결과 집계</span></div></div>
<div class="card" style="grid-column:span 2;background:#9AA8FF;border:2px solid #2C4266;border-radius:18px;padding:24px;color:#0E1726"><h3 style="margin:0 0 12px;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:28px">티켓 &amp; 인증</h3><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/인증 · &amp;/코드</b> <span style="color:#1B2536">본인 인증</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/티켓패널</b> <span style="color:#1B2536">1:1 문의 패널</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/포스타입티켓패널</b> <span style="color:#1B2536">멤버십 인증</span></div></div>
<div class="card" style="grid-column:span 2;background:#16233A;border:2px solid #2C4266;border-radius:18px;padding:24px"><h3 style="margin:0 0 12px;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:28px">출퇴근 &amp; 집중</h3><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/출근 · &amp;/퇴근</b> <span style="color:#C3CFE0">집중 시간 기록</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/타이머시작</b> <span style="color:#C3CFE0">개인 타이머</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/실적확인</b> <span style="color:#C3CFE0">활동 실적 조회</span></div></div>
<div class="card" style="grid-column:span 2;background:#16233A;border:2px solid #2C4266;border-radius:18px;padding:24px"><h3 style="margin:0 0 12px;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:28px">가벼운 재미</h3><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/주사위</b> <span style="color:#C3CFE0">숫자 뽑기</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">&amp;/강화</b> <span style="color:#C3CFE0">강화 게임</span></div><div style="padding:8px 0;border-top:1px solid rgba(14,23,38,.2);font-size:14px"><b style="font-family:monospace">주식·경제</b> <span style="color:#C3CFE0">가상 시장 시스템</span></div></div>
</div>
</section>

<section style="padding:0 56px 64px">
<div class="row2" style="display:flex;gap:36px;align-items:center;background:#16233A;border:2px solid #2C4266;border-radius:24px;padding:36px;box-shadow:6px 6px 0 #FFD23F">
<div style="flex:1.1">
<p style="margin:0 0 10px;font-weight:700;font-size:13px;letter-spacing:.08em;color:#FFD23F">웹 대시보드</p>
<h2 style="margin:0 0 12px;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:38px;line-height:1.15">디스코드로 로그인하면<br>웹에서도 관리해요</h2>
<p style="margin:0 0 20px;font-size:15px;line-height:1.6;color:#A9B8CE">계정 프로필과 내가 주인인 서버 목록만 확인해요. 로그인하면 명령어 제어 패널이 열려요.</p>
<a class="btn" href="/login" id="cta-login" style="display:inline-block;background:#5865F2;color:#fff;border:2px solid #2C4266;padding:12px 22px;font-weight:700;font-size:15px;border-radius:12px">디스코드로 로그인</a>
</div>
<div style="flex:1;display:flex;flex-direction:column;gap:10px;width:100%">
<div style="padding:14px 16px;border:2px solid #2C4266;border-radius:12px;background:#0B1220"><b>1. 로그인</b><div style="color:#A9B8CE;font-size:14px;margin-top:2px">디스코드 계정으로 한 번에 접속</div></div>
<div style="padding:14px 16px;border:2px solid #2C4266;border-radius:12px;background:#0B1220"><b>2. 프로필 확인</b><div style="color:#A9B8CE;font-size:14px;margin-top:2px">닉네임과 아바타가 상단에 표시</div></div>
<div style="padding:14px 16px;border:2px solid #2C4266;border-radius:12px;background:#0B1220"><b>3. 서버 골라 명령어 제어</b><div style="color:#A9B8CE;font-size:14px;margin-top:2px">서버 주인이 명령어 온오프 설정</div></div>
</div></div>
</section>

<section style="padding:0 56px 64px;text-align:center">
<h2 style="margin:0 0 12px;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:42px">문의 및 개발자 정보</h2>
<p style="margin:0 0 20px;font-size:16px;color:#A9B8CE">서비스 이용 중 문제가 생기면 편하게 연락 주세요.</p>
<div style="display:flex;gap:12px;justify-content:center;flex-wrap:wrap"><span style="border:2px solid #2C4266;border-radius:999px;padding:12px 22px;font-weight:700;font-size:15px;background:#9AA8FF;color:#0E1726">디스코드 p_lum1</span><a href="mailto:pigbank83@gmail.com" style="border:2px solid #2C4266;border-radius:999px;padding:12px 22px;font-weight:700;font-size:15px;background:#4DE1D2;color:#0E1726">pigbank83@gmail.com</a></div>
</section>
</div>

<!-- ⚙️ 명령어 제어 패널 탭 -->
<div id="tab-panel" class="tab">
<div class="doc-container" style="max-width:880px;margin:0 auto;padding:48px 20px 80px"><div class="doc-box" style="background:#16233A;border:2px solid #2C4266;border-radius:20px;padding:32px;box-shadow:6px 6px 0 #FFD23F">
<h1 style="margin:0 0 10px;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:36px;line-height:1.2">봇 명령어 제어 패널</h1>
<p style="margin:0 0 24px;font-size:15px;line-height:1.7;color:#C3CFE0">내가 주인인 서버를 고르면, 그 서버의 명령어를 켜고 끌 수 있어요. 서버마다 따로 저장되고 바로 적용돼요.</p>
<div style="display:flex;flex-direction:column;gap:12px">
<h3 style="margin:0 0 4px;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:22px;color:#FFD23F">1. 서버 선택</h3>
<div id="guild-list" style="display:flex;flex-direction:column;gap:10px"></div>
<p id="guild-empty" hidden style="margin:0;padding:16px;border:2px dashed #2C4266;border-radius:12px;color:#A9B8CE;line-height:1.6">내가 주인인 서버가 없어요. 서버를 만든 뒤 다시 로그인하면 이곳에 나타나요.</p>

<div id="cmd-area" hidden style="margin-top:20px;display:flex;flex-direction:column;gap:10px">
<h3 id="cmd-title" style="margin:0 0 4px;font-family:'Do Hyeon',sans-serif;font-weight:400;font-size:22px;color:#FFD23F">2. 명령어</h3>
<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 16px;border:2px solid #2C4266;border-radius:12px;background:#0B1220"><div><div style="font-weight:700;font-size:16px">주사위 명령어</div><div style="font-family:monospace;font-size:13px;color:#8FA1BD;margin-top:2px">&amp;/주사위</div></div><button id="btn-dice" class="cmd-btn" onclick="toggleCommand('dice')" style="min-width:84px;padding:8px 14px;font-weight:700;font-size:14px;border-radius:999px;border:2px solid #2C4266;color:#0E1726;background:#8FA1BD">불러오는 중</button></div>
<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 16px;border:2px solid #2C4266;border-radius:12px;background:#0B1220"><div><div style="font-weight:700;font-size:16px">강화 명령어</div><div style="font-family:monospace;font-size:13px;color:#8FA1BD;margin-top:2px">&amp;/강화</div></div><button id="btn-enhance" class="cmd-btn" onclick="toggleCommand('enhance')" style="min-width:84px;padding:8px 14px;font-weight:700;font-size:14px;border-radius:999px;border:2px solid #2C4266;color:#0E1726;background:#8FA1BD">불러오는 중</button></div>
<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 16px;border:2px solid #2C4266;border-radius:12px;background:#0B1220"><div><div style="font-weight:700;font-size:16px">청소 명령어</div><div style="font-family:monospace;font-size:13px;color:#8FA1BD;margin-top:2px">&amp;/청소</div></div><button id="btn-clean" class="cmd-btn" onclick="toggleCommand('clean')" style="min-width:84px;padding:8px 14px;font-weight:700;font-size:14px;border-radius:999px;border:2px solid #2C4266;color:#0E1726;background:#8FA1BD">불러오는 중</button></div>
<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 16px;border:2px solid #2C4266;border-radius:12px;background:#0B1220"><div><div style="font-weight:700;font-size:16px">추천 명령어</div><div style="font-family:monospace;font-size:13px;color:#8FA1BD;margin-top:2px">&amp;/골라</div></div><button id="btn-pick" class="cmd-btn" onclick="toggleCommand('pick')" style="min-width:84px;padding:8px 14px;font-weight:700;font-size:14px;border-radius:999px;border:2px solid #2C4266;color:#0E1726;background:#8FA1BD">불러오는 중</button></div>
<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;padding:14px 16px;border:2px solid #2C4266;border-radius:12px;background:#0B1220"><div><div style="font-weight:700;font-size:16px">도움말 명령어</div><div style="font-family:monospace;font-size:13px;color:#8FA1BD;margin-top:2px">&amp;/도움</div></div><button id="btn-help" class="cmd-btn" onclick="toggleCommand('help')" style="min-width:84px;padding:8px 14px;font-weight:700;font-size:14px;border-radius:999px;border:2px solid #2C4266;color:#0E1726;background:#8FA1BD">불러오는 중</button></div>
</div>

<div style="margin-top:16px;padding:20px;border:2px solid #2C4266;border-radius:14px;background:#0B1220;display:flex;flex-direction:column;gap:14px">
<h3 style="margin:0;font-family:'Do Hyeon',sans-serif;font-size:20px;color:#FFD23F">⚙️ 서버 환경 및 로그 설정</h3>

<div>
<label style="font-size:14px;font-weight:700;display:block;margin-bottom:6px">📋 모더레이션 로그 채널 (강퇴, 뮤트 등)</label>
<select id="setting-mod-log-channel" style="width:100%;padding:10px;background:#16233A;color:#EAF0F8;border:2px solid #2C4266;border-radius:8px;font-family:inherit">
<option value="">기본 (mod-log 채널)</option>
</select>
</div>

<div>
<label style="font-size:14px;font-weight:700;display:block;margin-bottom:6px">🚨 도배/보안 로그 채널 (자동 도배 차단 등)</label>
<select id="setting-spam-log-channel" style="width:100%;padding:10px;background:#16233A;color:#EAF0F8;border:2px solid #2C4266;border-radius:8px;font-family:inherit">
<option value="">지정 안 함 (모더레이션 로그와 공유)</option>
</select>
</div>

<div>
<label style="font-size:14px;font-weight:700;display:block;margin-bottom:6px">🎤 음성 로그 채널 (음성방 입장/퇴장/이동)</label>
<select id="setting-voice-log-channel" style="width:100%;padding:10px;background:#16233A;color:#EAF0F8;border:2px solid #2C4266;border-radius:8px;font-family:inherit">
<option value="">지정 안 함 (모더레이션 로그와 공유)</option>
</select>
</div>

<div>
<label style="font-size:14px;font-weight:700;display:block;margin-bottom:6px">🎉 환영 인사 출력 채널</label>
<select id="setting-welcome-channel" style="width:100%;padding:10px;background:#16233A;color:#EAF0F8;border:2px solid #2C4266;border-radius:8px;font-family:inherit"><option value="">사용 안 함</option></select>
</div>

<div>
<label style="font-size:14px;font-weight:700;display:block;margin-bottom:6px">💬 환영 인사 문구 ({user}, {server} 사용 가능)</label>
<textarea id="setting-welcome-msg" rows="3" placeholder="예: {user}님 환영합니다!" style="width:100%;padding:10px;background:#16233A;color:#EAF0F8;border:2px solid #2C4266;border-radius:8px;font-family:inherit;box-sizing:border-box"></textarea>
</div>

<div>
<label style="font-size:14px;font-weight:700;display:block;margin-bottom:6px">🖼️ 환영 이미지 / GIF 링크</label>
<input type="text" id="setting-welcome-img" placeholder="https://..." style="width:100%;padding:10px;background:#16233A;color:#EAF0F8;border:2px solid #2C4266;border-radius:8px;font-family:inherit;box-sizing:border-box">
</div>

<button class="btn" onclick="saveServerSettings()" style="background:#FFD23F;color:#0E1726;padding:10px 16px;font-weight:700;border-radius:8px;border:2px solid #2C4266;align-self:flex-start">설정 저장하기</button>
</div>

</div><p id="panel-msg" role="status" style="margin:14px 0 0;font-size:14px;color:#FFD23F;min-height:20px"></p></div></div>
</div>

<!-- 📄 이용약관 전문 탭 (100% 원본 복원) -->
<div id="tab-terms" class="tab">
<div class="doc-container" style="max-width:880px;margin:0 auto;padding:48px 20px 80px"><div class="doc-box doc" style="background:#16233A;border:2px solid #2C4266;border-radius:20px;padding:40px;box-shadow:6px 6px 0 #FFD23F">
<h1>[ TOKI ] 서비스 이용 약관 (Terms of Service)</h1>

<h2>제1조 (목적)</h2>
<p>본 약관은 [ TOKI ] (이하 "봇")이 제공하는 디스코드 애플리케이션 서비스의 이용 조건, 절차, 그리고 이용자와 개발자 간의 권리, 의무, 법적 책임 및 기타 필요한 사항을 명확히 규정함을 목적으로 합니다.</p>

<h2>제2조 (정의)</h2>
<p>본 약관에서 사용하는 용어의 정의는 다음과 같습니다.</p>
<ol>
<li>"봇(Bot)"이라 함은 파이썬(discord.py) 및 디스코드 API를 기반으로 제작되어 자동화된 서비스, 응답, 유틸리티, 오락 및 관리 기능을 제공하는 소프트웨어 애플리케이션을 의미합니다.</li>
<li>"개발자(Developer)"라 함은 본 봇을 직접 개발, 운영, 관리, 소유하며 본 서비스를 유지보수하는 주체(개인 또는 단체)를 의미합니다.</li>
<li>"이용자(User)"라 함은 봇이 접속한 디스코드 서버 내에서 봇에게 명령어를 입력하거나, 인터랙션(버튼, 선택 메뉴 등)을 수행하거나, 봇과 대화/반응을 진행하는 모든 사용자를 의미합니다.</li>
<li>"서버(Guild)"라 함은 디스코드 플랫폼 내에서 이용자들이 모여 소통하는 가상 공간을 의미합니다.</li>
<li>"서버 관리자(Server Owner/Admin)"라 함은 봇을 해당 디스코드 서버에 초대하거나 봇의 관리 권한을 설정할 수 있는 권한을 가진 유저를 의미합니다.</li>
<li>"서비스(Service)"라 함은 봇이 디스코드 채널 내에서 제공하는 모든 명령어, 답장, 자동 응답, 미니게임, 외부 API 연동 정보 출력 등의 기능을 통칭합니다.</li>
<li>"디스코드 플랫폼(Discord Platform)"이라 함은 Discord Inc.가 소유 및 운영하는 상용 커뮤니케이션 서비스 및 관련 API 생태계를 의미합니다.</li>
<li>"블랙리스트(Blacklist)"라 함은 약관 위반 또는 남용 행위로 인해 봇 서비스 이용이 영구적 또는 임시적으로 제한된 유저 또는 서버 목록을 의미합니다.</li>
</ol>

<h2>제3조 (약관의 효력, 동의 및 체결)</h2>
<ol>
<li>본 약관은 이용자가 본 봇을 디스코드 서버에 초대(추가)하거나, (&amp;/) 명령어 입력, 텍스트 명령어 실행, 메시지 답장(Reply), 버튼 클릭 등 봇과의 상호작용을 시작하는 즉시 효력이 발생하며 이용 계약이 체결됩니다.</li>
<li>이용자가 본 약관 및 개인정보 처리방침의 내용에 동의하지 않는 경우, 봇과의 상호작용을 중단하거나 봇을 서버에서 추방(Kick/Remove)함으로써 언제든지 이용 계약을 해지할 수 있습니다.</li>
<li>본 약관은 Discord Inc.의 서비스 약관(Discord Terms of Service), 개발자 약관(Developer Terms), 개발자 정책(Developer Policy) 및 커뮤니티 가이드라인을 전적으로 준수합니다.</li>
<li>본 약관의 내용과 Discord Inc.의 공식 정책이 충돌할 경우, Discord Inc.의 공식 정책이 우선하여 적용됩니다.</li>
<li>만 13세 미만(또는 해당 국가 법률이 정한 법정 최소 연령 미만)의 아동은 본 봇을 이용할 수 없으며, 보호자의 동의 없이 아동이 이를 위반하여 사용하는 경우 발생한 모든 문제에 대한 책임은 이용자 본인 및 법정대리인에게 있습니다.</li>
<li>서버 관리자가 봇을 서버에 추가하는 경우, 해당 서버 내 다른 구성원들에게도 본 약관이 적용됨을 안내하고 동의를 구한 것으로 간주합니다.</li>
<li>본 약관은 디스코드 플랫폼 환경 내에서 제공되는 봇 서비스에 한해 효력을 가집니다.</li>
<li>이용자는 봇을 사용하는 해당 디스코드 서버의 자체 커뮤니티 규칙을 준수해야 하며, 서버 내 규정 위반으로 인한 제재는 개발자와 무관합니다.</li>
</ol>

<h2>제4조 (서비스의 내용, 변경 및 제공)</h2>
<ol>
<li>봇은 디스코드 플랫폼 상에서 다음과 같은 상세 서비스를 제공합니다.
<ul>
<li>텍스트 기반 사용자 대화, 멘션 및 메시지 답장(Reply)을 활용한 자동 응답 서비스</li>
<li>서버 관리, 유저 제어, 역할/권한 설정 지원 유틸리티</li>
<li>주사위 굴리기, 제비뽑기, 선택지 골라주기, 미니게임 등 엔터테인먼트 기능</li>
<li>외부 API 및 웹 연동을 통한 실시간 정보 검색, 데이터 가공 및 출력 기능</li>
<li>유저 간 자연스러운 상호작용 및 커뮤니티 활성화 지원 기능</li>
</ul>
</li>
<li>본 봇이 제공하는 모든 기본 기능은 원칙적으로 무료로 제공됩니다.</li>
<li>개발자는 시스템 업데이트, 서버 점검, 버그 수정, 성능 최적화, 데이터베이스 구조 변경, 호스팅 환경 이전 등을 위하여 사전 통지 없이 서비스의 일부 또는 전부를 변경, 일시 중단할 수 있습니다.</li>
<li>개발자는 봇의 과도한 리소스 점유 및 스팸 방지를 위하여 명령어별 쿨타임(Cooldown), 일일/시간당 호출 횟수 제한, 입력 글자 수 제한을 설정할 수 있습니다.</li>
<li>본 봇은 24시간 상시 운용을 목표로 하나, 무중단 및 무오류 서비스를 보장하지는 않습니다.</li>
<li>Discord Inc.의 API 장애, 서버 점검, 정책 개정 또는 외부 호스팅 업체의 네트워크 장애 등으로 인하여 특정 기능이 제한되거나 서비스가 전면 중단될 수 있습니다.</li>
<li>개발자는 신규 기능의 추가, 기존 기능의 변경 또는 폐지 시 봇의 공지 명령어, 상태 메시지, 또는 공식 안내 페이지를 통해 이를 고지할 수 있습니다.</li>
<li>오픈 소스 라이브러리 및 호스팅 환경의 기술적 제한(예: 음성 모듈 미지원 등)으로 인해 특정 기능의 구현이 제한될 수 있습니다.</li>
</ol>

<h2>제5조 (이용자의 의무 및 금지 행위)</h2>
<p>이용자는 본 봇을 이용할 때 다음 각 호의 행위를 절대 해서는 안 되며, 아래 행위를 유도하거나 방조해서도 안 됩니다.</p>
<ol>
<li><strong>과도한 부하 유발</strong>: 매크로, 매크로 스크립트, 자율 실행 프로그램, 도배성 명령어 연속 입력 등을 이용하여 봇에 과도한 트래픽을 전송하고 서버 성능을 저하시키는 행위</li>
<li><strong>버그 및 취약점 악용</strong>: 봇의 소프트웨어적 오류, 로직 허점, 취약점을 의도적으로 탐색/악용하거나 이를 수정 요청 없이 제3자에게 유포, 공유, 판매하는 행위</li>
<li><strong>디스코드 공식 가이드라인 위반</strong>: Discord 서비스 약관 및 커뮤니티 가이드라인에 위배되는 불법 행위, 악성코드 유포, 피싱, 스팸 행위에 봇을 악용하는 행위</li>
<li><strong>사칭 및 명예훼손</strong>: 봇, 봇 개발자, 운영진 또는 타인의 명칭과 권한을 도용하여 타인을 속이거나 명예를 훼손, 모독하는 행위</li>
<li><strong>불법/해악 콘텐츠 생성</strong>: 봇을 이용해 불법 정보, 음란물, 폭력적 문구, 차별/혐오 표현, 성희롱, 혐오 발언, 지적재산권 침해 콘텐츠를 생성, 요청, 유포하는 행위</li>
<li><strong>역공학 및 보안 공격</strong>: 봇의 소스 코드를 무단 추출, 디컴파일, 리버스 엔지니어링하려 하거나 봇의 DB 및 호스팅 서버를 해킹, DDoD 공격하는 행위</li>
<li><strong>무단 상업적 재판매</strong>: 개발자의 사전 서면 승인 없이 봇의 기능, 권한, 생성 결과물을 상업적으로 재판매, 대여, 유료 서비스화하는 행위</li>
<li><strong>봇 응답 방해</strong>: 봇의 권한을 고의로 박탈하거나 봇이 메시지를 보낼 수 없는 채널에서 연속 호출하는 등 정상 작동을 고의 방해하는 행위</li>
<li><strong>제재 회피</strong>: 부계정 생성, IP 변경, 서버 재초대 등의 방법으로 봇의 차단(Blacklist) 제재를 고의로 회피하려는 행위</li>
</ol>

<h2>제6조 (서비스 이용 제한 및 계정 제재)</h2>
<ol>
<li>이용자가 제5조의 금지 행위를 위반하거나 본 약관을 준수하지 않을 경우, 개발자는 별도의 사전 경고 없이 다음 각 호의 제재 조치를 단독 재량으로 취할 수 있습니다.
<ul>
<li>특정 명령어 및 특정 기능 사용의 임시 정지 (쿨타임 강제 부여)</li>
<li>해당 유저의 봇 이용 영구 차단 (User Blacklist)</li>
<li>해당 디스코드 서버 전체의 봇 이용 차단 (Guild Blacklist)</li>
<li>봇 데이터베이스에 저장된 해당 유저/서버 관련 데이터의 즉시 파기</li>
<li>심각한 위반 건에 대한 Discord Trust &amp; Safety 팀 및 법적 수사기관에의 신고</li>
</ul>
</li>
<li>제재 조치에 대해 이의가 있는 이용자는 아래 문의처를 통해 소명 자료를 제출하고 재검토를 요청할 수 있습니다. 단, 재검토 승인 여부는 전적으로 개발자의 판단에 따릅니다.</li>
<li>이용 제한 조치로 인해 이용자가 입은 불이익, 손해, 데이터 상실에 대해 개발자는 어떠한 보상이나 법적 책임도 지지 않습니다.</li>
<li>차단된 유저가 새로운 계정이나 다른 서버를 통해 제재를 회피하려는 경우, 해당 계정 및 관련 서버 역시 연좌 차단될 수 있습니다.</li>
<li>제재의 수위, 기준, 차단 기간의 결정 권한은 전적으로 개발자에게 있습니다.</li>
</ol>

<h2>제7조 (면책 조항 및 책임의 한계)</h2>
<ol>
<li>본 봇은 "있는 그대로(AS-IS)" 및 "제공 가능한 범위(AS-AVAILABLE)" 내에서 제공되며, 서비스의 무오류성, 완벽성, 지속성, 안전성, 특정 목적 적합성을 어떠한 형태로도 보장하지 않습니다.</li>
<li>개발자는 천재지변, 전쟁, 디스코드(Discord Inc.) 본사의 서버 장애 및 API 정책 변경, 외부 호스팅 서버 장애, 디도스 공격 등 불가항력적 사유로 인한 서비스 중단 및 데이터 유실에 대해 책임을 지지 않습니다.</li>
<li>이용자가 봇을 사용하는 과정에서 다른 이용자 또는 제3자와 발생한 분쟁, 손해, 정신적 피해, 명예훼손 등에 대해 개발자는 어떠한 법적 책임도 지지 않습니다.</li>
<li>봇이 출력하는 모든 정보(검색 결과, 미니게임 결과, 자동 응답 내용 등)의 정확성, 신뢰성, 완전성에 대해 개발자는 보장하지 않으며, 이를 바탕으로 내린 이용자의 결정에 대한 책임은 전적으로 이용자 본인에게 있습니다.</li>
<li>봇 서비스의 일시 중단, 기능 변경, 종료 또는 데이터 파기로 인해 이용자에게 발생한 직·간접적, 징벌적, 결과적 손해에 대해 개발자는 손해배상 책임을 지지 않습니다.</li>
<li>이용자가 봇의 권한 설정, 채널 관리, 서버 설정을 잘못하여 발생한 서버 내부 피해(메시지 삭제, 권한 오남용 등)에 대해 개발자는 책임을 지지 않습니다.</li>
<li>제3자 서비스(외부 API, 웹 사이트 등)의 장애, 오류, 제공 중단으로 인해 봇의 관련 기능이 정상 작동하지 않는 경우 개발자는 책임을 면합니다.</li>
<li>봇의 개발 환경(Python, JavaScript, VSCodroid, 파이썬 가상 환경 등)의 고유한 특성으로 발생하는 시스템적 제한 및 오류에 대해 개발자는 책임을 지지 않습니다.</li>
</ol>

<h2>제8조 (약관의 개정, 변경 및 고지)</h2>
<ol>
<li>개발자는 관련 법령, 디스코드 개발자 정책의 개정, 기술적 필요성, 또는 서비스 내용의 수정에 따라 본 약관을 개정할 수 있습니다.</li>
<li>개정된 약관은 본 안내 페이지에 게시함으로써 효력이 발생하며, 게시판 상단에 최신 수정 일자를 명시합니다.</li>
<li>이용자가 개정된 약관의 효력 발생일 이후에도 봇을 계속 사용할 경우, 변경된 약관 내용에 최종적으로 동의한 것으로 간주됩니다.</li>
<li>약관의 중대한 변경이 있는 경우 봇의 공지 명령어, 상태 메시지, 또는 서버 안내 채널을 통해 추가로 고지할 수 있습니다.</li>
<li>이용자는 정기적으로 본 안내 페이지를 방문하여 약관의 변경 사항을 직접 확인할 의무가 있으며, 약관 미숙지로 인해 발생한 손해는 개발자가 책임지지 않습니다.</li>
<li>본 약관의 일부 조항이 법원에 의해 무효로 판정되더라도, 나머지 조항의 효력에는 영향을 미치지 않습니다.</li>
</ol>

<div style="margin-top:24px;padding-top:16px;border-top:1px solid rgba(255,255,255,0.1);font-size:13px;color:#A9B8CE">
<p>• <strong>시행 및 최종 수정일</strong>: 2026년 10월 21일</p>
<p>• <strong>개발자 및 약관 문의처</strong>: p_lum1 (Discord) / pigbank83@gmail.com (Gmail)</p>
</div></div></div>
</div>

<!-- 🔒 개인정보 처리방침 전문 탭 (100% 원본 복원) -->
<div id="tab-privacy" class="tab">
<div class="doc-container" style="max-width:880px;margin:0 auto;padding:48px 20px 80px"><div class="doc-box doc" style="background:#16233A;border:2px solid #2C4266;border-radius:20px;padding:40px;box-shadow:6px 6px 0 #FFD23F">
<h1>[ TOKI ] 개인정보 처리방침 (Privacy Policy)</h1>

<p>[ TOKI ] (이하 "봇")은 이용자의 개인정보 및 데이터 보호를 매우 중요하게 생각하며, 대한민국 개인정보 보호법 및 디스코드(Discord Inc.)의 개발자 정책(Developer Policy)과 API 데이터 이용 규정을 철저히 준수합니다. 본 방침은 봇이 서비스를 제공하는 과정에서 어떤 데이터를 수집, 이용, 보관, 파기하는지 명확히 공개합니다.</p>

<h2>제1조 (수집하는 정보의 항목 및 수집 방법)</h2>
<p>본 봇은 서비스의 정상적인 기능 수행 및 오남용 방지를 위하여 최소한의 데이터만을 자동 수집합니다. 봇은 사용자의 실명, 전화번호, 이메일, 주민등록번호, 주소, 금융 정보 등 직접적인 개인 식별 정보(PII)를 절대로 요구하거나 수집하지 않습니다.</p>

<p><strong>자동으로 수집 및 처리되는 데이터 항목:</strong></p>
<ol>
<li><strong>디스코드 유저 ID (User ID)</strong>: 명령어를 입력하거나 봇과 상호작용을 진행한 유저의 디스코드 고유 식별 번호</li>
<li><strong>디스코드 서버 ID (Guild ID)</strong>: 봇이 참가하여 작동 중인 디스코드 서버의 고유 식별 번호</li>
<li><strong>디스코드 채널 ID (Channel ID)</strong>: 명령어 및 메시지가 전송된 디스코드 채널의 고유 식별 번호</li>
<li><strong>디스코드 메시지 ID (Message ID)</strong>: 사용자 멘션, 답장(Reply), 특정 메시지 추적 및 반응 처리를 위한 고유 번호</li>
<li><strong>봇 커스텀 설정 데이터</strong>: 서버별 봇 설정값 (명령어 프리픽스, 자동 응답 유무, 권한 설정, 경고 내역 등)</li>
<li><strong>시스템 로그 데이터</strong>: 명령어 실행 시각, 실행된 명령어 명칭, 발생한 예외/오류 메시지 및 스택 트레이스</li>
<li><strong>임시 메시지 텍스트</strong>: 봇 명령어 처리에 필요한 최소한의 입력 문자열 (단, 답변 생성 및 전송 즉시 메모리에서 전면 파기됨)</li>
</ol>

<p><strong>수집 방법:</strong></p>
<ul>
<li>디스코드 API(Gateway 이벤트)를 통한 실시간 자동 수집</li>
<li>사용자가 슬래시(/) 명령어, 텍스트 메시지, 답장(Reply)을 전송할 때 시스템에 의해 자동 기록</li>
</ul>

<h2>제2조 (개인정보 및 데이터의 수집·이용 목적)</h2>
<p>수집된 모든 데이터는 명시된 다음의 목적 범위 내에서만 엄격히 사용됩니다.</p>
<ol>
<li><strong>명령어 응답 및 서비스 제공</strong>: 유저가 요청한 명령어 처리, 사용자 멘션(`@mention`) 및 메시지 답장(Reply) 기능 수행</li>
<li><strong>서버별 커스텀 환경 유지</strong>: 서버별 봇 설정값의 보존 및 지속적인 서비스 상태 유지</li>
<li><strong>사용자 식별 및 대화 맥락 유지</strong>: 대화형 서비스 제공 시 명령어를 요청한 사용자를 정확히 인식하고 반응하기 위함</li>
<li><strong>스팸 및 어뷰징 방지</strong>: 도배, 매크로, 시스템 버그 악용 유저의 봇 이용 차단(Blacklist) 관리 및 시스템 방어</li>
<li><strong>오류 디버깅 및 안정성 확보</strong>: 서비스 장애 및 예외 발생 시 원인 분석, 버그 수정, 가상 환경(VSCodroid) 호환성 최적화</li>
<li><strong>통계 및 서비스 개선</strong>: 명령어별 호출 빈도 및 사용 패턴 분석을 통한 신규 기능 개발 및 서버 성능 개선</li>
<li><strong>디스코드 개발자 정책 준수</strong>: Discord Inc.의 개발자약관 준수 증빙 및 부정 사용에 대한 감사 대응</li>
</ol>

<h2>제3조 (데이터의 보유, 보관 기간 및 파기 절차)</h2>
<ol>
<li><strong>원칙적인 보관 기간</strong>: 이용자의 데이터는 서비스 제공을 위해 필요한 기간 동안만 보유되며, 이용 목적이 달성되면 지체 없이 파기합니다.</li>
<li><strong>서버 이탈 시 자동 파기</strong>: 이용자가 봇을 서버에서 추방(Kick)하거나 봇이 스스로 퇴장하는 경우, 해당 서버와 관련된 저장 데이터는 최대 30일 이내에 영구 파기됩니다.</li>
<li><strong>시스템 로그 파기</strong>: 버그 수정 및 보안 점검 목적으로 수집된 임시 로그 데이터는 수집일로부터 최대 30일 보관 후 정기적으로 자동 삭제됩니다.</li>
<li><strong>임시 메시지 데이터의 즉시 파기</strong>: 명령어 처리 및 답장을 위해 메모리에 로드된 메시지 내용 텍스트는 응답 전송 완료 즉시 소멸합니다.</li>
<li><strong>파기 방법</strong>: 데이터베이스 및 서버 메모리에 저장된 파일 형태의 정보는 기술적으로 복구 및 재생이 불가능한 방법을 사용하여 완전 삭제합니다.</li>
<li><strong>수동 삭제 요청</strong>: 이용자가 본인의 디스코드 ID 관련 데이터의 즉시 삭제를 요청할 경우, 본인 확인 후 지체 없이 데이터베이스에서 영구 삭제 처리합니다.</li>
<li><strong>법령에 의한 보존</strong>: 관련 법령의 규정에 따라 보존할 의무가 있는 경우, 해당 법령이 정한 기간 동안 분리 보관 후 파기합니다.</li>
</ol>

<h2>제4조 (개인정보의 제3자 제공, 위탁 및 데이터 매매 금지)</h2>
<ol>
<li>봇은 이용자의 데이터를 외부에 매각, 대여, 공유, 양도하거나 제3자에게 절대로 제공하지 않습니다.</li>
<li><strong>데이터 브로커 및 광고 네트워크 금지</strong>: 수집된 어떠한 데이터도 데이터 브로커, 광고업체, 마케팅 회사에 매매하거나 제공하지 않습니다.</li>
<li><strong>AI 모델 무단 학습 금지</strong>: 이용자의 메시지 및 수집된 데이터는 개발자의 사전 명시적 동의 없이 외부 AI 모델(LLM 등)의 훈련 데이터로 무단 활용되지 않습니다.</li>
<li><strong>디스코드 플랫폼 통신</strong>: 디스코드 봇의 구조상 모든 데이터 통신은 Discord Inc.의 글로벌 서버 네트워크를 통과하여 전송됩니다.</li>
<li><strong>호스팅 위탁</strong>: 봇의 실행 및 데이터 저장에 사용하는 클라우드/호스팅 서버 제공업체는 서비스 유지 목적으로만 위탁 이용됩니다.</li>
<li><strong>법적 제출 의무</strong>: 법령의 규정에 의거하거나, 수사 목적으로 법률에 정해진 절차와 방법에 따라 수사기관의 정식 요구가 있는 경우 예외적으로 데이터가 제공될 수 있습니다.</li>
</ol>

<h2>제5조 (이용자의 권리 및 데이터 제어 방법)</h2>
<p>이용자는 언제든지 본인의 데이터 수집 및 처리에 대해 다음과 같은 권리를 행사할 수 있습니다.</p>
<ol>
<li><strong>서비스 이용 거부</strong>: 봇에게 명령어를 입력하지 않거나 상호작용을 중단함으로써 데이터 수집을 즉시 거부할 수 있습니다.</li>
<li><strong>서버 연동 해제</strong>: 봇을 디스코드 서버에서 추방(Kick)하여 해당 서버 내 데이터 수집을 즉시 중단시킬 수 있습니다.</li>
<li><strong>데이터 삭제 요청권</strong>: 아래 개발자 문의처를 통해 본인의 디스코드 유저 ID를 제공하고, 저장된 본인의 모든 데이터 삭제를 요구할 수 있습니다.</li>
<li><strong>데이터 열람 요청권</strong>: 본인과 관련되어 데이터베이스에 저장된 데이터 항목의 열람 및 확인을 요청할 수 있습니다.</li>
<li><strong>데이터 정정 요청권</strong>: 본인의 서버 설정값 등 저장된 데이터에 오류가 있는 경우 정정을 요청할 수 있습니다.</li>
<li><strong>동의 철회권</strong>: 개인정보 처리 동의를 언제든지 철회할 수 있으며, 이 경우 봇 이용이 영구 제한될 수 있습니다.</li>
<li><strong>처리 기한</strong>: 데이터 삭제, 열람, 정정 요청은 접수된 날로부터 영업일 기준 7일 이내에 처리되고 결과가 통보됩니다.</li>
</ol>

<h2>제6조 (데이터 보안 및 안전성 확보 조치)</h2>
<p>개발자는 수집된 데이터의 유출, 변조, 훼손을 막기 위해 다음과 같은 기술적·관리적 보안 조치를 취하고 있습니다.</p>
<ol>
<li><strong>접근 권한의 최소화</strong>: 수집된 데이터 및 데이터베이스에 대한 접근 권한은 봇 개발자 본인으로 엄격히 제한됩니다.</li>
<li><strong>중요 데이터 암호화</strong>: 데이터베이스에 저장되는 주요 데이터 및 디스코드 API 토큰, 인증 정보는 암호화되어 보관됩니다.</li>
<li><strong>보호 전송 프로토콜 적용</strong>: 모든 데이터 전송은 SSL/TLS, WSS 등 암호화된 전송 구간을 통해 안전하게 처리됩니다.</li>
<li><strong>환경변수 분리 관리</strong>: 디스코드 봇 토큰 및 DB 접속용 비밀키는 소스 코드 내에 직접 기재하지 않고 환경 변수(`.env`)로 분리하여 엄격히 보호합니다.</li>
<li><strong>시스템 점검 및 보안 업데이트</strong>: 외부 침입 및 해킹에 대비하여 최신 라이브러리 보안 패치를 지속 적용합니다.</li>
<li><strong>보안 사고 대응 절차</strong>: 데이터 유출 등 보안 사고 발생을 인지한 경우, 지체 없이 관련 법령 및 디스코드 정책에 따라 이용자에게 고지하고 피해 최소화 조치를 취합니다.</li>
</ol>

<h2>제7조 (개인정보 처리방침의 개정 및 공지)</h2>
<ol>
<li>본 개인정보 처리방침은 법률, 디스코드 개발자 정책, 또는 봇 서비스 내용의 변경에 따라 수정될 수 있습니다.</li>
<li>방침이 변경되는 경우, 변경 사항 및 시행 일자가 본 안내 페이지를 통해 사전 공지됩니다.</li>
<li>이용자는 정기적으로 본 페이지를 방문하여 변경 사항을 직접 확인할 책임이 있습니다.</li>
<li>본 방침과 관련한 개인정보 보호 문의, 불만 처리, 데이터 삭제 요청은 아래 문의처로 연락해 주시기 바랍니다.</li>
</ol>

<div style="margin-top:24px;padding-top:16px;border-top:1px solid rgba(255,255,255,0.1);font-size:13px;color:#A9B8CE">
<p>• <strong>시행 및 최종 수정일</strong>: 2026년 10월 21일</p>
<p>• <strong>개인정보 보호 책임자 및 문의처</strong>: p_lum1 (Discord) / pigbank83@gmail.com (Gmail)</p>
</div></div></div>
</div>

<footer style="background:#070D18;color:#9FB0C8;padding:24px 20px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:12px;font-size:14px">
<span style="font-family:'Do Hyeon',sans-serif;font-size:22px;color:#EAF0F8">TOKI<span style="color:#FFD23F">.</span></span>
<span style="display:flex;gap:4px">
<button onclick="switchTab('terms')" style="background:none;border:0;color:#D8D2C4;font-size:13px;padding:8px">이용약관</button>
<button onclick="switchTab('privacy')" style="background:none;border:0;color:#D8D2C4;font-size:13px;padding:8px">개인정보 처리방침</button>
</span>
</footer>
</div>

<script>
function $(id){return document.getElementById(id)}
var loggedIn=false, currentGuild=null, guilds=[];

function switchTab(t){
  if(t==='panel'&&!loggedIn)t='landing';
  document.querySelectorAll('.tab').forEach(function(e){e.classList.toggle('active',e.id==='tab-'+t)});
  document.querySelectorAll('.nav-btn').forEach(function(b){b.classList.toggle('on',b.id==='nav-'+t)});
  document.querySelectorAll('.mob-btn').forEach(function(b){b.classList.toggle('on',b.id==='mob-nav-'+t)});
  try{history.replaceState(null,'',t==='landing'?location.pathname:'#'+t)}catch(e){}
  window.scrollTo({top:0,behavior:'smooth'});
  if(t==='panel')loadGuilds();
}

function scrollToFeatures(){
  switchTab('landing');
  setTimeout(function(){var s=$('features-section');if(s)s.scrollIntoView({behavior:'smooth'})},100);
}

function setMsg(t){var m=$('panel-msg');if(m)m.textContent=t||''}

function updateButtonUI(btn,on){
  btn.textContent=on?'사용 중':'중지됨';
  btn.style.background=on?'#4DE1D2':'#FFD23F';
}

async function api(url,opts){
  var r=await fetch(url,Object.assign({cache:'no-store',credentials:'same-origin'},opts||{}));
  var d=null;try{d=await r.json()}catch(e){}
  return {status:r.status,data:d};
}

function guildCard(g){
  var base='display:flex;align-items:center;gap:12px;padding:10px 14px;border-radius:12px;background:#0B1220;color:#EAF0F8;text-align:left;font-size:15px;font-weight:700;width:100%;box-sizing:border-box;font-family:inherit;';
  var el=document.createElement(g.bot_in?'button':'a');
  el.setAttribute('data-gid',g.id);
  el.style.cssText=base+'border:2px solid '+(g.id===currentGuild?'#FFD23F':'#2C4266')+(g.bot_in?';cursor:pointer':';text-decoration:none');
  
  var icon;
  if(g.icon_url){
    icon=document.createElement('img');icon.src=g.icon_url;icon.alt='';icon.width=36;icon.height=36;
    icon.style.cssText='width:36px;height:36px;border-radius:10px;object-fit:cover;flex:none';
  } else {
    icon=document.createElement('span');icon.textContent=(g.name||'?').charAt(0);
    icon.style.cssText='width:36px;height:36px;border-radius:10px;background:#9AA8FF;color:#0E1726;display:flex;align-items:center;justify-content:center;flex:none';
  }
  
  var name=document.createElement('span');name.textContent=g.name;
  name.style.cssText='flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap';
  
  var tag=document.createElement('span');
  tag.style.cssText='font-size:12px;font-weight:700;padding:5px 10px;border-radius:999px;flex:none;'+(g.bot_in?'background:#4DE1D2;color:#0E1726':'background:#FFD23F;color:#0E1726');
  tag.textContent=g.bot_in?'선택':'봇 초대하기';
  
  el.appendChild(icon);el.appendChild(name);el.appendChild(tag);
  if(g.bot_in){
    el.addEventListener('click',function(){selectGuild(g.id)});
  } else {
    el.href=g.invite_url;el.target='_blank';el.rel='noopener noreferrer';
  }
  return el;
}

function renderGuilds(){
  var box=$('guild-list');box.textContent='';
  guilds.forEach(function(g){box.appendChild(guildCard(g))});
  $('guild-empty').hidden=guilds.length>0;
}

async function loadGuilds(){
  setMsg('');
  try{
    var res=await api('/api/guilds');
    if(res.status===401){setMsg('로그인이 필요해요. 다시 로그인해 주세요.');return}
    guilds=(res.data&&res.data.guilds)||[];
    renderGuilds();
    if(currentGuild&&!guilds.some(function(g){return g.id===currentGuild&&g.bot_in})){currentGuild=null;$('cmd-area').hidden=true}
  }catch(e){setMsg('서버 목록을 불러오지 못했어요. 잠시 후 다시 시도해 주세요.')}
}

async function selectGuild(gid){
  currentGuild=gid;renderGuilds();setMsg('');
  var g=guilds.filter(function(x){return x.id===gid})[0];
  $('cmd-title').textContent=(g?g.name:'서버')+'의 명령어';
  $('cmd-area').hidden=false;
  document.querySelectorAll('.cmd-btn').forEach(function(b){b.textContent='불러오는 중';b.style.background='#8FA1BD'});
  try{
    var res=await api('/api/guilds/'+gid+'/commands');
    if(res.status!==200){setMsg(res.status===403?'이 서버를 관리할 권한이 없어요.':'명령어 상태를 불러오지 못했어요.');return}
    var c=res.data.config;
    Object.keys(c).forEach(function(k){var b=$('btn-'+k);if(b)updateButtonUI(b,c[k])});

    loadGuildSettings(gid);
  }catch(e){setMsg('명령어 상태를 불러오지 못했어요. 잠시 후 다시 시도해 주세요.')}
}

async function loadGuildSettings(gid) {
  try {
    var chanRes = await api('/api/guilds/' + gid + '/channels');
    var channels = (chanRes.data && chanRes.data.channels) || [];
    
    var modLogSelect = $('setting-mod-log-channel');
    var spamLogSelect = $('setting-spam-log-channel');
    var voiceLogSelect = $('setting-voice-log-channel');
    var welSelect = $('setting-welcome-channel');
    
    if(modLogSelect) modLogSelect.innerHTML = '<option value="">기본 (mod-log 채널)</option>';
    if(spamLogSelect) spamLogSelect.innerHTML = '<option value="">지정 안 함 (모더레이션 로그와 공유)</option>';
    if(voiceLogSelect) voiceLogSelect.innerHTML = '<option value="">지정 안 함 (모더레이션 로그와 공유)</option>';
    if(welSelect) welSelect.innerHTML = '<option value="">사용 안 함</option>';
    
    channels.forEach(function(c) {
      if(modLogSelect) modLogSelect.innerHTML += '<option value="' + c.id + '">#' + c.name + '</option>';
      if(spamLogSelect) spamLogSelect.innerHTML += '<option value="' + c.id + '">#' + c.name + '</option>';
      if(voiceLogSelect) voiceLogSelect.innerHTML += '<option value="' + c.id + '">#' + c.name + '</option>';
      if(welSelect) welSelect.innerHTML += '<option value="' + c.id + '">#' + c.name + '</option>';
    });

    var setRes = await api('/api/guilds/' + gid + '/settings');
    if (setRes.status === 250 || (setRes.status === 200 && setRes.data && setRes.data.settings)) {
      var s = setRes.data.settings;
      if(modLogSelect) modLogSelect.value = s.mod_log_channel_id || "";
      if(spamLogSelect) spamLogSelect.value = s.spam_log_channel_id || "";
      if(voiceLogSelect) voiceLogSelect.value = s.voice_log_channel_id || "";
      if(welSelect) welSelect.value = s.welcome_channel_id || "";
      if($('setting-welcome-msg')) $('setting-welcome-msg').value = s.welcome_message || "";
      if($('setting-welcome-img')) $('setting-welcome-img').value = s.welcome_image || "";
    }
  } catch(e) {
    console.error("설정 로드 실패:", e);
  }
}

async function saveServerSettings() {
  if (!currentGuild) {
    setMsg('먼저 서버를 선택해 주세요.');
    return;
  }
  
  var payload = {
    mod_log_channel_id: $('setting-mod-log-channel') ? $('setting-mod-log-channel').value : "",
    spam_log_channel_id: $('setting-spam-log-channel') ? $('setting-spam-log-channel').value : "",
    voice_log_channel_id: $('setting-voice-log-channel') ? $('setting-voice-log-channel').value : "",
    welcome_channel_id: $('setting-welcome-channel') ? $('setting-welcome-channel').value : "",
    welcome_message: $('setting-welcome-msg') ? $('setting-welcome-msg').value : "",
    welcome_image: $('setting-welcome-img') ? $('setting-welcome-img').value : ""
  };

  try {
    var res = await api('/api/guilds/' + currentGuild + '/settings', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(payload)
    });
    
    if (res.status === 200 && res.data && res.data.success) {
      setMsg('서버 설정을 성공적으로 저장했어요!');
    } else {
      setMsg('저장에 실패했어요. 권한을 확인해 주세요.');
    }
  } catch(e) {
    setMsg('설정 저장 중 오류가 발생했습니다.');
  }
}

async function toggleCommand(cmd){
  if(!currentGuild){setMsg('먼저 서버를 선택해 주세요.');return}
  setMsg('');
  try{
    var res=await api('/api/guilds/'+currentGuild+'/commands',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({command:cmd})});
    if(res.status===401){setMsg('로그인이 필요해요. 다시 로그인해 주세요.');return}
    if(res.status===403){setMsg('이 서버를 관리할 권한이 없어요.');return}
    var b=$('btn-'+cmd);if(b&&res.data&&res.data.config)updateButtonUI(b,res.data.config[cmd]);
    setMsg('저장했어요.');
  }catch(e){setMsg('저장하지 못했어요. 다시 시도해 주세요.')}
}

async function loadUser(){
  try{
    var res=await api('/api/user');var d=res.data;
    if(d&&d.logged_in){
      loggedIn=true;
      $('login-container').hidden=true;
      $('user-profile-container').hidden=false;
      $('user-name').textContent=d.username;
      $('user-avatar').src=d.avatar_url;
      var cta=$('cta-login');if(cta)cta.hidden=true;
      $('nav-panel').hidden=false;
      $('mob-nav-panel').hidden=false;
    }
  }catch(e){}
}

window.addEventListener('DOMContentLoaded',async function(){
  await loadUser();
  var h=location.hash.replace('#','');
  switchTab(['terms','privacy','panel'].indexOf(h)>=0?h:'landing');
  window.scrollTo(0,0);
});
</script>
</body>
</html>"""

@app.route('/')
def home():
    return HOME_HTML

@app.route('/login')
def login():
    state = _secrets.token_urlsafe(16)
    session['oauth_state'] = state
    params = urlencode({
        'client_id': CLIENT_ID,
        'redirect_uri': REDIRECT_URI,
        'response_type': 'code',
        'scope': 'identify guilds',
        'state': state,
    })
    return redirect(f"https://discord.com/api/oauth2/authorize?{params}")

@app.route('/callback')
def callback():
    code = request.args.get('code')
    if not code:
        return redirect('/')

    expected = session.pop('oauth_state', None)
    if not expected or request.args.get('state') != expected:
        return redirect('/login')

    token_data = {
        'client_id': CLIENT_ID,
        'client_secret': CLIENT_SECRET,
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': REDIRECT_URI
    }
    headers = {
        'Content-Type': 'application/x-www-form-urlencoded',
        'User-Agent': 'DiscordBot (https://toki-hbfd.onrender.com, 1.0)'
    }
    try:
        response = requests.post('https://discord.com/api/oauth2/token', data=token_data, headers=headers, timeout=10)
    except requests.RequestException as e:
        print("Discord 토큰 요청 실패:", e)
        return "디스코드 서버와 통신하지 못했습니다. 잠시 후 다시 시도해 주세요.", 502

    if response.status_code != 200:
        print("Discord OAuth 오류:", response.status_code, response.text[:200])
        return "디스코드 로그인에 실패했습니다. 다시 시도해 주세요.", 400

    access_token = response.json().get('access_token')
    if not access_token:
        return redirect('/')

    auth = {'Authorization': f'Bearer {access_token}'}
    try:
        user_info = requests.get('https://discord.com/api/users/@me', headers=auth, timeout=10).json()
        user_id = int(user_info['id'])
    except Exception as e:
        print("Discord 유저 정보 조회 실패:", e)
        return "유저 정보를 불러오지 못했습니다. 다시 시도해 주세요.", 502

    owned = []
    try:
        gres = requests.get('https://discord.com/api/users/@me/guilds', headers=auth, timeout=10)
        if gres.status_code == 200:
            for g in gres.json():
                if g.get('owner'):
                    icon = g.get('icon')
                    owned.append({
                        "id": str(g['id']),
                        "name": g.get('name', '서버'),
                        "icon_url": f"https://cdn.discordapp.com/icons/{g['id']}/{icon}.png?size=64" if icon else None,
                    })
    except Exception as e:
        print("서버 목록 조회 실패:", e)

    try:
        r.setex(f"owned_guilds:{user_id}", 60 * 60 * 24 * 7, json.dumps(owned[:50], ensure_ascii=False))
    except Exception as e:
        print("서버 목록 저장 실패:", e)

    session.clear()
    session.permanent = True
    session['user_id'] = user_id
    session['username'] = user_info.get('global_name') or user_info.get('username', '사용자')
    session['avatar'] = user_info.get('avatar')

    get_user("web", user_id)
    return redirect('/')

@app.route('/api/user')
def api_user():
    if 'user_id' in session:
        user_id = session['user_id']
        avatar_id = session.get('avatar')

        if avatar_id:
            ext = "gif" if str(avatar_id).startswith("a_") else "png"
            avatar_url = f"https://cdn.discordapp.com/avatars/{user_id}/{avatar_id}.{ext}?size=64"
        else:
            avatar_url = "https://cdn.discordapp.com/embed/avatars/0.png"

        return _no_store(jsonify({
            "logged_in": True,
            "username": session.get('username', '사용자'),
            "user_id": str(user_id),
            "avatar_url": avatar_url,
        }))
    return _no_store(jsonify({"logged_in": False}))

@app.route('/api/guilds/<gid>/channels')
def api_guild_channels(gid):
    uid = session.get('user_id')
    if not uid:
        return jsonify({"error": "login_required"}), 401
    if not can_manage(uid, gid):
        return jsonify({"error": "forbidden"}), 403
    
    bg = _bot_guild(gid)
    if bg:
        channels = [{"id": str(c.id), "name": c.name} for c in bg.text_channels]
        return _no_store(jsonify({"channels": channels}))
    
    # 🌟 [추가] Render 대기 모드일 경우 Redis에 동기화된 채널 목록 불러오기
    try:
        raw = r.get(f"guild_channels:{gid}")
        if raw:
            return _no_store(jsonify({"channels": json.loads(raw)}))
    except Exception:
        pass
        
    return jsonify({"channels": []})

@app.route('/api/guilds/<gid>/settings', methods=['GET', 'POST'])
def api_guild_settings(gid):
    uid = session.get('user_id')
    if not uid:
        return jsonify({"success": False, "error": "login_required"}), 401
    if not can_manage(uid, gid):
        return jsonify({"success": False, "error": "forbidden"}), 403

    # 🌟 Redis에서 항상 최신 설정 불러오기 (디스코드 명령어와 실시간 동기화)
    global guild_config
    guild_config = load_guild_config()
    gcfg = guild_config.setdefault(str(gid), {})

    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        if 'mod_log_channel_id' in data:
            gcfg['log_channel_id'] = str(data['mod_log_channel_id'])
        if 'log_channel_id' in data:
            gcfg['log_channel_id'] = str(data['log_channel_id'])
        if 'spam_log_channel_id' in data:
            gcfg['spam_log_channel_id'] = str(data['spam_log_channel_id'])
        if 'voice_log_channel_id' in data:
            gcfg['voice_log_channel_id'] = str(data['voice_log_channel_id'])
        if 'welcome_channel_id' in data:
            gcfg['welcome_channel_id'] = str(data['welcome_channel_id'])
        if 'welcome_message' in data:
            gcfg['welcome_message'] = str(data['welcome_message'])
        if 'welcome_image' in data:
            gcfg['welcome_image'] = str(data['welcome_image'])
        save_guild_config()
        return _no_store(jsonify({"success": True}))
    
    settings = {
        "mod_log_channel_id": gcfg.get("log_channel_id", ""),
        "spam_log_channel_id": gcfg.get("spam_log_channel_id", ""),
        "voice_log_channel_id": gcfg.get("voice_log_channel_id", ""),
        "welcome_channel_id": gcfg.get("welcome_channel_id", ""),
        "welcome_message": gcfg.get("welcome_message", ""),
        "welcome_image": gcfg.get("welcome_image", "")
    }
    return _no_store(jsonify({"success": True, "settings": settings}))

@app.route('/api/guilds/<gid>/commands', methods=['GET', 'POST'])
def api_guild_commands(gid):
    uid = session.get('user_id')
    if not uid:
        return jsonify({"error": "login_required"}), 401
    if not can_manage(uid, gid):
        return jsonify({"error": "forbidden"}), 403

    gcfg = guild_config.setdefault(str(gid), {})
    
    # POST 요청 시 해당 명령어 상태 반전(토글) 및 저장
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        cmd = data.get('command')
        if cmd in COMMAND_LABELS:
            current_state = gcfg.get(cmd, True)
            gcfg[cmd] = not current_state
            save_guild_config()

    # 현재 서버의 명령어 설정 상태 반환 (기본값 True)
    config = {k: gcfg.get(k, True) for k in COMMAND_LABELS}
    return _no_store(jsonify({"config": config}))

@app.route('/logout')
def logout():
    session.clear()
    return redirect('/')


# ==================== 5. 디스코드 봇 설정 및 명령어 ====================

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

# 🌟 슬래시 명령어(팝업 메뉴)를 지원하기 위한 맞춤형 봇 클래스
class MyBot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        # 봇이 켜질 때 슬래시 명령어를 디스코드에 자동 동기화
        await self.tree.sync()
        print("✅ 디스코드 공식 슬래시 명령어 동기화 완료!")

# 기존과 똑같이 client라는 이름으로 인스턴스화합니다.
client = MyBot()

@tasks.loop(hours=1)
async def stock_update_loop():
    update_stock_market()
    print(f"주식 시장 갱신 완료! \n{current_news}")

@stock_update_loop.before_loop
async def before_stock_loop():
    await client.wait_until_ready()

class DeleteConfirmView(discord.ui.View):
    def __init__(self, author_id, guild_id, message_obj=None):
        super().__init__(timeout=30)  # 30초 동안 응답이 없으면 타임오버
        self.author_id = author_id
        self.guild_id = guild_id
        self.message_obj = message_obj

    # [확인] 버튼 (interaction이 앞으로 와야 합니다)
    @discord.ui.button(label="데이터 영구 삭제", style=discord.ButtonStyle.danger, emoji="🚨")
    async def confirm_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("❌ 본인의 요청에만 응답할 수 있습니다.", ephemeral=True)
            return

        user_id = str(self.author_id)
        guild_id = self.guild_id

        try:
            # 1. 메모리 데이터 삭제 및 저장
            if guild_id in user_data and user_id in user_data[guild_id]:
                del user_data[guild_id][user_id]
                save_data()

            # 2. Redis 데이터 키 삭제
            keys_to_delete = [
                f"owned_guilds:{user_id}",
                f"user_data:{user_id}",
                f"user_warnings:{user_id}",
                f"timer_start:{user_id}",
                f"timer_total:{user_id}",
                f"work_start:{user_id}"
            ]
            for key in keys_to_delete:
                r.delete(key)

            for child in self.children:
                child.disabled = True
            
            # 성공 메시지로 변경 후 잠시 대기했다가 삭제
            await interaction.response.edit_message(
                content="🗑️ 모든 데이터가 성공적으로 영구 삭제되었습니다. 잠시 후 메시지가 사라집니다.", 
                view=self
            )
            
            await asyncio.sleep(3)
            try:
                await interaction.delete_original_response()
            except Exception:
                pass

        except Exception as e:
            print(f"데이터 삭제 처리 중 오류: {e}")
            await interaction.response.send_message("❌ 데이터 삭제 중 오류가 발생했습니다.", ephemeral=True)
        
        self.stop()

    # [취소] 버튼 (interaction이 앞으로 와야 합니다)
    @discord.ui.button(label="취소", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.author_id:
            await interaction.response.send_message("❌ 본인의 요청에만 응답할 수 있습니다.", ephemeral=True)
            return

        for child in self.children:
            child.disabled = True

        # 취소 메시지로 변경 후 잠시 대기했다가 삭제
        await interaction.response.edit_message(
            content="✅ 데이터 삭제 요청이 **취소**되었습니다. 잠시 후 메시지가 사라집니다.", 
            view=self
        )
        
        await asyncio.sleep(3)
        try:
            await interaction.delete_original_response()
        except Exception:
            pass

        self.stop()

    # 시간 초과(Timeout) 되었을 때 자동 삭제 처리
    async def on_timeout(self):
        for child in self.children:
            child.disabled = True
        
        if self.message_obj:
            try:
                await self.message_obj.edit(
                    content="⌛ 시간이 초과되어 데이터 삭제 요청이 **자동 취소**되었습니다. 잠시 후 메시지가 사라집니다.", 
                    view=None
                )
                await asyncio.sleep(3)
                await self.message_obj.delete()
            except Exception:
                pass

# 💳 [독립 클래스] 포스타입 인증 티켓 닫기 뷰
class ClosePostypeTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🔒 인증 완료 및 티켓 닫기", style=discord.ButtonStyle.danger, custom_id="close_postype_ticket_btn")
    async def close_ticket(self, button: discord.ui.Button, interaction: discord.Interaction): # 👈 순서 변경 완료
        await interaction.response.defer(ephemeral=True)
        is_admin = interaction.user.guild_permissions.manage_channels or interaction.user.guild_permissions.administrator
        
        if str(interaction.user.id) in str(interaction.channel.overwrites) or is_admin:
            await interaction.followup.send("🔒 잠시 후 인증 티켓 채널이 삭제됩니다...", ephemeral=True)
            await asyncio.sleep(3)
            try:
                await interaction.channel.delete(reason="포스타입 인증 완료에 따른 티켓 종료")
            except Exception as e:
                print(f"포스타입 채널 삭제 오류: {e}")
        else:
            await interaction.followup.send("❌ 본인의 티켓이거나 관리자만 닫을 수 있습니다!", ephemeral=True)


# 💳 [독립 클래스] 포스타입 인증 티켓 생성 뷰
class PostypeTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="💳 포스타입 멤버십 인증하기", style=discord.ButtonStyle.success, custom_id="postype_ticket_btn")
    async def create_postype_ticket(self, button: discord.ui.Button, interaction: discord.Interaction): # 👈 순서 변경 완료
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        user = interaction.user

        safe_username = "".join(c for c in user.name if c.isalnum()).lower()
        channel_name = f"인증-{safe_username}"

        existing_channel = discord.utils.get(guild.text_channels, name=channel_name)
        if existing_channel:
            await interaction.followup.send(f"❌ 이미 작성 중인 인증 티켓이 있습니다: {existing_channel.mention}", ephemeral=True)
            return

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            user: discord.PermissionOverwrite(read_messages=True, send_messages=True, attach_files=True),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True, manage_channels=True)
        }

        for role in guild.roles:
            if role.permissions.administrator or role.permissions.manage_channels or role.permissions.manage_roles:
                overwrites[role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

        category = discord.utils.get(guild.categories, name="티켓") or discord.utils.get(guild.categories, name="인증")

        try:
            ticket_channel = await guild.create_text_channel(
                name=channel_name,
                category=category,
                overwrites=overwrites,
                reason=f"{user.name}님의 포스타입 인증 티켓 생성"
            )

            embed = discord.Embed(
                title="💳 포스타입 멤버십 인증 안내",
                description=f"안녕하세요 {user.mention}님!\n\n"
                            f"포스타입에서 멤버십 후원을 완료하셨다면, 아래 정보 중 **하나를 캡처해서 이 채널에 올려주세요.**\n"
                            f"• **포스타입 결제 완료 영수증**\n"
                            f"• **마이페이지 멤버십 구독 상태 화면**\n\n"
                            f"⚙️ 관리자가 확인 후 바로 프리미엄 역할을 부여해 드립니다!",
                color=discord.Color.gold(),
                timestamp=discord.utils.utcnow()
            )
            embed.set_footer(text="TOKI Bot 포스타입 전용 인증 시스템")

            await ticket_channel.send(content=f"{user.mention}", embed=embed, view=ClosePostypeTicketView())
            await interaction.followup.send(f"✅ 인증 티켓 채널이 생성되었습니다: {ticket_channel.mention}", ephemeral=True)

        except Exception as e:
            await interaction.followup.send(f"❌ 티켓 채널 생성 중 오류가 발생했습니다: {e}", ephemeral=True)


# 🎫 [독립 클래스] 일반 문의 티켓 닫기 뷰
class CloseGeneralTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🔒 티켓 닫기", style=discord.ButtonStyle.danger, custom_id="close_general_ticket_btn")
    async def close_ticket(self, button: discord.ui.Button, interaction: discord.Interaction): # 👈 순서 변경 완료
        await interaction.response.defer(ephemeral=True)
        is_admin = interaction.user.guild_permissions.manage_channels or interaction.user.guild_permissions.administrator
        
        if str(interaction.user.id) in str(interaction.channel.overwrites) or is_admin:
            await interaction.followup.send("🔒 잠시 후 티켓 채널이 삭제됩니다...", ephemeral=True)
            await asyncio.sleep(3)
            try:
                await interaction.channel.delete(reason="유저 또는 관리자에 의한 티켓 종료")
            except Exception as e:
                print(f"일반 티켓 채널 삭제 오류: {e}")
        else:
            await interaction.followup.send("❌ 본인의 티켓이거나 관리자만 닫을 수 있습니다!", ephemeral=True)


# 🎫 [독립 클래스] 일반 문의 티켓 생성 뷰
class GeneralTicketView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="🎫 1:1 문의 티켓 열기", style=discord.ButtonStyle.primary, custom_id="general_ticket_btn")
    async def create_general_ticket(self, button: discord.ui.Button, interaction: discord.Interaction): # 👈 순서 변경 완료
        await interaction.response.defer(ephemeral=True)

        guild = interaction.guild
        user = interaction.user

        safe_username = "".join(c for c in user.name if c.isalnum()).lower()
        channel_name = f"티켓-{safe_username}"

        existing_channel = discord.utils.get(guild.text_channels, name=channel_name)
        if existing_channel:
            await interaction.followup.send(f"❌ 이미 열려 있는 티켓이 있습니다: {existing_channel.mention}", ephemeral=True)
            return

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            user: discord.PermissionOverwrite(read_messages=True, send_messages=True, attach_files=True),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True, manage_channels=True)
        }

        for role in guild.roles:
            if role.permissions.administrator or role.permissions.manage_channels or role.permissions.manage_roles:
                overwrites[role] = discord.PermissionOverwrite(read_messages=True, send_messages=True)

        category = discord.utils.get(guild.categories, name="티켓") or discord.utils.get(guild.categories, name="문의")

        try:
            ticket_channel = await guild.create_text_channel(
                name=channel_name,
                category=category,
                overwrites=overwrites,
                reason=f"{user.name}님의 일반 문의 티켓 생성"
            )

            embed = discord.Embed(
                title="🎫 1:1 비밀 문의 채널",
                description=f"안녕하세요 {user.mention}님!\n\n"
                            f"이곳은 **나와 관리자만 볼 수 있는 1:1 전용 채널**입니다.\n"
                            f"궁금한 점이나 건의사항, 신고 내용을 상세히 적어주시면 담당자가 확인 후 답변드립니다.",
                color=discord.Color.from_rgb(99, 102, 241),
                timestamp=discord.utils.utcnow()
            )
            embed.set_footer(text="TOKI Bot 고객 지원 시스템")

            await ticket_channel.send(content=f"{user.mention}", embed=embed, view=CloseGeneralTicketView())
            await interaction.followup.send(f"✅ 티켓 채널이 생성되었습니다: {ticket_channel.mention}", ephemeral=True)

        except Exception as e:
            await interaction.followup.send(f"❌ 티켓 채널 생성 중 오류가 발생했습니다: {e}", ephemeral=True)

@client.event
async def on_ready():
    # 폰(VSCodroid) 환경에서는 락을 무조건 덮어씌워 메인으로 작동하게 함
    is_render = os.environ.get("RENDER", False)
    if is_render:
        is_primary = r.set("toki_bot_master_lock", "running", nx=True, ex=120)
        if not is_primary:
            print("⚠️ [중복 실행 감지] 이미 다른 환경에서 봇이 구동 중입니다! 이 인스턴스는 대기합니다.")
            return
    else:
        # VSCodroid 환경에서는 강제로 락을 갱신하고 메인으로 실행
        r.set("toki_bot_master_lock", "running", ex=120)

    print(f'성공적으로 로그인했습니다: {client.user}')

    r.delete("bot_joined_guilds")
    for g in client.guilds:
        r.sadd("bot_joined_guilds", str(g.id))
        channels_data = [{"id": str(c.id), "name": c.name} for c in g.text_channels]
        r.set(f"guild_channels:{g.id}", json.dumps(channels_data, ensure_ascii=False))

    client.add_view(PostypeTicketView())
    client.add_view(GeneralTicketView())
    client.add_view(ClosePostypeTicketView())
    client.add_view(CloseGeneralTicketView())
    
    if not stock_update_loop.is_running():
        stock_update_loop.start()

    if not weekly_monday_settlement.is_running():
        weekly_monday_settlement.start()
    
    # on_ready 함수 내부 등에 추가
    if not weekly_enhance_reset_loop.is_running():
        weekly_enhance_reset_loop.start()
    
    if not check_inactive_guilds.is_running():
        check_inactive_guilds.start()

    # 1. 봇 구동 완료 알림 웹훅 전송
    send_warning_webhook(
        title="🔵 [Bot Ready] TOKI 봇이 성공적으로 구동되었습니다!",
        description=f"현재 봇이 정상 작동 중이며, 총 **{len(client.guilds)}개**의 서버에 연결되어 있습니다.",
        color=discord.Color.blue()
    )

# 2. 연결된 서버 목록 개발자 개인 DM 전송 (중복 실행 방지 락 적용)
    ready_lock_key = "lock:bot_ready_notification"
    # 30초 동안은 똑같은 ready 알림이 중복 전송되지 않도록 락 설정
    if r.set(ready_lock_key, "sent", nx=True, ex=30):
        DEVELOPER_ID = int(os.environ.get("DEVELOPER_ID", 833473620466204672))  # 본인의 디스코드 유저 ID
        try:
            owner = await client.fetch_user(DEVELOPER_ID)
            if owner:
                guilds = client.guilds
                total_count = len(guilds)
                if total_count > 0:
                    for idx, g in enumerate(guilds, start=1):
                        joined_time = g.me.joined_at.strftime("%Y년 %m월 %d일 %A %p %I:%M") if (hasattr(g.me, 'joined_at') and g.me.joined_at) else "날짜 정보 없음"
                        for en_day, kr_day in {"Monday": "월요일", "Tuesday": "화요일", "Wednesday": "수요일", "Thursday": "목요일", "Friday": "금요일", "Saturday": "토요일", "Sunday": "일요일"}.items():
                            joined_time = joined_time.replace(en_day, kr_day)
                        joined_time = joined_time.replace("AM", "오전").replace("PM", "오후")

                        msg_text = (
                            f"📅 **{joined_time}** ••• **{idx}/{total_count}**\n"
                            f"> 🏰 **서버명**: {g.name} (`ID: {g.id}`)\n"
                            f"> 👥 **멤버 수**: `{g.member_count}명` | 👑 **서버 주인**: `{g.owner.name if g.owner else '알 수 없음'}`"
                        )
                        
                        embed = discord.Embed(
                            title=f"🏰 연결된 서버 목록 ({idx}/{total_count})",
                            description=msg_text,
                            color=discord.Color.blue(),
                            timestamp=discord.utils.utcnow()
                        )
                        embed.set_footer(text="TOKI Bot 상태 모니터링 시스템")
                        
                        await owner.send(embed=embed)
                        await asyncio.sleep(0.4)
        except Exception as e:
            print(f"서버 목록 DM 전송 오류: {e}")

# ==================== 🔴 봇 종료 알림 (빨간불) ====================
def on_shutdown():
    send_warning_webhook(
        title="🔴 [Bot Shutdown] TOKI 봇이 종료되었습니다.",
        description="봇 프로세스가 종료되었거나 재구동 준비 중입니다.",
        color=discord.Color.red()
    )

atexit.register(on_shutdown)


# ==================== 🟡 오류 감지 알림 (노란불) ====================
# 1. 명령어 실행 중 오류(응답 실패 등) 발생 시 노란불 웹훅
@client.event
async def on_command_error(message, error):
    err_tb = "".join(traceback.format_exception(type(error), error, error.__traceback__))
    send_warning_webhook(
        title="명령어 실행 오류 / 응답 실패 감지",
        description="유저가 명령어를 실행하는 과정에서 예외가 발생하여 정상적인 응답이 나가지 않았습니다.",
        error_details=err_tb
    )

# 2. 백그라운드 프로세스/터미널 에러 발생 시 노란불 웹훅
@client.event
async def on_error(event, *args, **kwargs):
    err_tb = traceback.format_exc()
    send_warning_webhook(
        title=f"백그라운드 프로세스 오류 ({event})",
        description="봇 내부 로직 또는 백그라운드 루프에서 오류가 발생하여 점검이 필요합니다.",
        error_details=err_tb
    )

# 📥 TOKI 봇이 새로운 서버에 입장할 때마다 개발자에게 DM 알림 전송
@client.event
async def on_guild_join(guild):
    # 🔒 중복 실행 방지 락 (10초 안에 같은 서버 입장 이벤트가 처리되었다면 무시)
    lock_key = f"lock:guild_join:{guild.id}"
    if not r.set(lock_key, "locked", nx=True, ex=10):
        return
    
    r.sadd("bot_joined_guilds", str(guild.id))

    owner_id = int(os.environ.get("DEVELOPER_ID", 833473620466204672)) # 본인의 디스코드 유저 ID
    try:
        owner = await client.fetch_user(owner_id)
        if owner:
            from datetime import datetime
            join_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            
            embed = discord.Embed(
                title="📥 [TOKI] 새로운 서버 입장 알림",
                description=f"TOKI 봇이 새로운 디스코드 서버에 초대되었습니다!",
                color=discord.Color.green(),
                timestamp=discord.utils.utcnow()
            )
            embed.add_field(name="🏰 서버 이름", value=guild.name, inline=True)
            embed.add_field(name="🆔 서버 ID", value=str(guild.id), inline=True)
            embed.add_field(name="👥 멤버 수", value=f"{guild.member_count}명", inline=True)
            embed.add_field(name="👑 서버 주인", value=f"{guild.owner.name if guild.owner else '알 수 없음'}", inline=True)
            embed.add_field(name="🕒 입장 시각", value=join_time, inline=False)
            embed.set_footer(text="TOKI Bot 서버 입장 모니터링 시스템")

            await owner.send(embed=embed)
    except Exception as e:
        print(f"서버 입장 DM 알림 전송 오류: {e}")

# 📤 TOKI 봇이 서버에서 퇴장(추방)될 때 개발자에게 DM 알림 전송
@client.event
async def on_guild_remove(guild):
    # 🔒 중복 실행 방지 락 (10초 안에 같은 서버 퇴장 이벤트가 처리되었다면 무시)
    lock_key = f"lock:guild_remove:{guild.id}"
    if not r.set(lock_key, "locked", nx=True, ex=10):
        return

    r.srem("bot_joined_guilds", str(guild.id))

    owner_id = int(os.environ.get("DEVELOPER_ID", 833473620466204672)) # 본인의 디스코드 유저 ID
    try:
        owner = await client.fetch_user(owner_id)
        if owner:
            from datetime import datetime
            leave_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            embed = discord.Embed(
                title="📤 [TOKI] 서버 퇴장/추방 알림",
                description=f"TOKI 봇이 디스코드 서버에서 퇴장(추방)되었습니다.",
                color=discord.Color.red(),
                timestamp=discord.utils.utcnow()
            )
            embed.add_field(name="🏰 서버 이름", value=guild.name, inline=True)
            embed.add_field(name="🆔 서버 ID", value=str(guild.id), inline=True)
            embed.add_field(name="🕒 퇴장 시각", value=leave_time, inline=False)
            embed.set_footer(text="TOKI Bot 서버 퇴장 모니터링 시스템")

            await owner.send(embed=embed)
    except Exception as e:
        print(f"서버 퇴장 DM 알림 전송 오류: {e}")

# 🛡️ 1. 유저 입장 시 서버별 설정된 미인증 역할 자동 부여 이벤트
@client.event
async def on_member_join(member):
    global guild_config
    guild_config = load_guild_config()

    guild_id = str(member.guild.id)
    gcfg = guild_config.get(guild_id, {})
    unverified_role_name = gcfg.get("unverified_role")  # 해제 상태면 None
    
    # 미인증 역할이 설정되어 있는 경우에만 역할 부여
    if unverified_role_name:
        role = discord.utils.get(member.guild.roles, name=unverified_role_name)
        if role:
            try:
                await member.add_roles(role, reason="서버 입장 시 미인증 역할 자동 부여")
            except Exception as e:
                print(f"입장 역할 부여 오류: {e}")
    
    # 🌟 서버별 맞춤 환영 인사 및 GIF 전송 로직
    try:
        custom_msg = gcfg.get("welcome_message")
        target_channel_id = gcfg.get("welcome_channel_id")
        welcome_image = gcfg.get("welcome_image")
        
        if custom_msg and target_channel_id:
            channel = member.guild.get_channel(int(target_channel_id))
            if channel:
                formatted_msg = custom_msg.replace("{user}", member.mention).replace("{server}", member.guild.name)
                
                embed = discord.Embed(
                    title="🎉 새로운 멤버 입장!",
                    description=formatted_msg,
                    color=discord.Color.green(),
                    timestamp=discord.utils.utcnow()
                )
                embed.set_thumbnail(url=member.display_avatar.url)
                if welcome_image:
                    embed.set_image(url=welcome_image)
                embed.set_footer(text=f"{member.guild.name} 환영 시스템")
                
                await channel.send(embed=embed)
    except Exception as e:
        print(f"환영 인사 전송 오류: {e}")
    
    try:
        key = f"spam_record:{member.id}"
        raw = r.get(key)
        if raw:
            records = json.loads(raw)
            owner = member.guild.owner
            if owner:
                embed = discord.Embed(
                    title="⚠️ [보안 경고] 도배 이력이 있는 유저 입장 감지",
                    description=f"귀하의 서버 **{member.guild.name}**에 과거 다른 서버에서 도배 이력이 있는 유저가 입장했습니다.",
                    color=discord.Color.red()
                )
                embed.add.field(name="유저 정보", value=f"{member.mention} (`{member.name}`, ID: `{member.id}`)", inline=False)

                history_text = ""
                for rec in records[-3]:
                    from datetime import datetime
                    time_str = datetime.fromtimestamp(rec['time']).strftime('%Y-&m-%d %H:%M')
                    history_text += f"- **서버** {rec['guild']} | **사유** {rec['reason']} ({time_str})\n"
                
                embed.add_field(name="도배 이력 요약", value=history_text if history_text else "이력 있음", inline=False)
                embed.set_footer(text="TOKI Bot 통합 보안 시스템")

                await owner.send(embed=embed)
    except Exception as e:
        print(f"도배 이력 DM 알림 전송 오류: {e}")
    
@client.event
async def on_guild_channel_update(before, after):
    g = after.guild
    channels_data = [{"id": str(c.id), "name": c.name} for c in g.text_channels]
    r.set(f"guild_channels:{g.id}", json.dumps(channels_data, ensure_ascii=False))

@client.event
async def on_guild_channel_create(channel):
    g = channel.guild
    channels_data = [{"id": str(c.id), "name": c.name} for c in g.text_channels]
    r.set(f"guild_channels:{g.id}", json.dumps(channels_data, ensure_ascii=False))

@client.event
async def on_guild_channel_delete(channel):
    g = channel.guild
    channels_data = [{"id": str(c.id), "name": c.name} for c in g.text_channels]
    r.set(f"guild_channels:{g.id}", json.dumps(channels_data, ensure_ascii=False))

# ==========================================================
# 🛡️ 최적화된 모더레이션 슬래시 명령어 모음
# ==========================================================

# 공통 에러 핸들러 (권한 부족 등의 예외 처리)
async def handle_mod_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        missing = ", ".join(error.missing_permissions)
        msg = f"❌ 이 명령어를 실행하기 위한 권한이 부족합니다. (필요한 권한: `{missing}`)"
    else:
        msg = f"❌ 명령어 실행 중 오류가 발생했습니다: {error}"
        
    if not interaction.response.is_done():
        await interaction.response.send_message(msg, ephemeral=True)
    else:
        await interaction.followup.send(msg, ephemeral=True)


# 1. 청소 (웹 패널 설정 연동 추가)
@client.tree.command(name="청소", description="지정한 갯수만큼 메시지를 삭제합니다.")
@app_commands.describe(amount="삭제할 메시지 개수 (1~100)")
@app_commands.checks.has_permissions(manage_messages=True)
async def clear_messages(interaction: discord.Interaction, amount: int):
    # 웹 패널 비활성화 여부 확인
    if not bot_config.get("clean", True):
        await interaction.response.send_message("❌ 이 명령어는 현재 해당 서버 관리자에 의해 **비활성화**되어 있습니다.", ephemeral=True)
        return

    if amount < 1 or amount > 100:
        await interaction.response.send_message("❌ 1부터 100 사이의 숫자만 입력해주세요.", ephemeral=True)
        return
    
    await interaction.response.defer(ephemeral=True)
    
    try:
        deleted = await interaction.channel.purge(limit=amount)
        await interaction.followup.send(f"🧹 성공적으로 **{len(deleted)}개**의 메시지를 삭제했습니다.", ephemeral=True)
        await send_mod_log(
            interaction.guild,
            "🧹 메시지 청소",
            f"**채널:** {interaction.channel.mention}\n**관리자:** {interaction.user.mention} (`{interaction.user.id}`)\n**삭제 개수:** {len(deleted)}개"
        )
    except Exception as e:
        await interaction.followup.send(f"❌ 메시지 청소 중 오류가 발생했습니다: {e}", ephemeral=True)

clear_messages.onerror = handle_mod_command_error


@client.tree.command(name="잠금", description="현재 채널을 잠급니다 (일반 유저 채팅 금지).")
@app_commands.checks.has_permissions(manage_channels=True)
async def lock_channel(interaction: discord.Interaction):
    channel = interaction.channel
    try:
        overwrite = channel.overwrites_for(interaction.guild.default_role)
        
        # 💡 이미 잠겨있는지 확인하는 조건 추가
        if overwrite.send_messages is False:
            await interaction.response.send_message("❌ 이 채널은 이미 잠겨 있습니다.", ephemeral=True)
            return

        overwrite.send_messages = False
        await channel.set_permissions(interaction.guild.default_role, overwrite=overwrite)
        await interaction.response.send_message("🔒 현재 채널이 잠금 처리되었습니다.")
        await send_mod_log(interaction.guild, "🔒 채널 잠금", f"**채널:** {channel.mention}\n**관리자:** {interaction.user.mention}")
    except Exception as e:
        await interaction.response.send_message(f"❌ 채널 잠금 실패: {e}", ephemeral=True)

lock_channel.onerror = handle_mod_command_error


@client.tree.command(name="잠금해제", description="현재 채널의 잠금을 해제합니다.")
@app_commands.checks.has_permissions(manage_channels=True)
async def unlock_channel(interaction: discord.Interaction):
    channel = interaction.channel
    try:
        overwrite = channel.overwrites_for(interaction.guild.default_role)
        
        # 💡 이미 잠금이 해제되어 있는지 확인 (send_messages가 False가 아닌 경우)
        if overwrite.send_messages is not False:
            await interaction.response.send_message("❌ 이 채널은 이미 잠금이 해제되어 있습니다.", ephemeral=True)
            return

        overwrite.send_messages = None  # 기본 권한으로 복원
        await channel.set_permissions(interaction.guild.default_role, overwrite=overwrite)
        await interaction.response.send_message("🔓 현재 채널 잠금이 해제되었습니다.")
        await send_mod_log(interaction.guild, "🔓 채널 잠금 해제", f"**채널:** {channel.mention}\n**관리자:** {interaction.user.mention}")
    except Exception as e:
        await interaction.response.send_message(f"❌ 채널 잠금 해제 실패: {e}", ephemeral=True)

unlock_channel.onerror = handle_mod_command_error


# 2. 뮤트 (빠른 작업이므로 즉시 응답)
@client.tree.command(name="뮤트", description="해당 유저를 타임아웃(채팅 금지) 처리합니다.")
@app_commands.describe(member="대상 유저", minutes="뮤트할 시간(분)", reason="사유")
@app_commands.checks.has_permissions(moderate_members=True)
async def mute_member(interaction: discord.Interaction, member: discord.Member, minutes: int, reason: str = "사유 없음"):
    if member.top_role >= interaction.user.top_role and interaction.guild.owner != interaction.user:
        await interaction.response.send_message("❌ 자신보다 권한이 높거나 같은 유저는 뮤트할 수 없습니다.", ephemeral=True)
        return

    duration = discord.utils.utcnow() + discord.timedelta(minutes=minutes)
    try:
        await member.timeout(duration, reason=reason)
        await interaction.response.send_message(f"🔇 **{member}** 님을 {minutes}분 동안 뮤트했습니다. (사유: {reason})")
        await send_mod_log(
            interaction.guild,
            "🔇 유저 뮤트 (타임아웃)",
            f"**대상:** {member.mention} (`{member.id}`)\n**관리자:** {interaction.user.mention}\n**기간:** {minutes}분\n**사유:** {reason}"
        )
    except Exception as e:
        await interaction.response.send_message(f"❌ 뮤트 처리 중 오류가 발생했습니다: {e}", ephemeral=True)

mute_member.onerror = handle_mod_command_error


# 3. 언뮤트
@client.tree.command(name="언뮤트", description="해당 유저의 타임아웃을 해제합니다.")
@app_commands.describe(member="대상 유저")
@app_commands.checks.has_permissions(moderate_members=True)
async def unmute_member(interaction: discord.Interaction, member: discord.Member):
    try:
        await member.timeout(None)
        await interaction.response.send_message(f"🔊 **{member}** 님의 뮤트가 해제되었습니다.")
        await send_mod_log(
            interaction.guild,
            "🔊 유저 뮤트 해제",
            f"**대상:** {member.mention} (`{member.id}`)\n**관리자:** {interaction.user.mention}"
        )
    except Exception as e:
        await interaction.response.send_message(f"❌ 뮤트 해제 중 오류가 발생했습니다: {e}", ephemeral=True)

unmute_member.onerror = handle_mod_command_error


# 4. 강퇴
@client.tree.command(name="강퇴", description="해당 유저를 서버에서 추방합니다.")
@app_commands.describe(member="대상 유저", reason="사유")
@app_commands.checks.has_permissions(kick_members=True)
async def kick_member(interaction: discord.Interaction, member: discord.Member, reason: str = "사유 없음"):
    if member.top_role >= interaction.user.top_role and interaction.guild.owner != interaction.user:
        await interaction.response.send_message("❌ 자신보다 권한이 높거나 같은 유저는 강퇴할 수 없습니다.", ephemeral=True)
        return

    try:
        await member.kick(reason=reason)
        await interaction.response.send_message(f"👢 **{member}** 님을 서버에서 강퇴했습니다. (사유: {reason})")
        await send_mod_log(
            interaction.guild,
            "👢 유저 강퇴",
            f"**대상:** {member.mention} (`{member.id}`)\n**관리자:** {interaction.user.mention}\n**사유:** {reason}"
        )
    except Exception as e:
        await interaction.response.send_message(f"❌ 강퇴 처리 중 오류가 발생했습니다: {e}", ephemeral=True)

kick_member.onerror = handle_mod_command_error


# 🗑️ 데이터 삭제 슬래시 명령어 (/데이터삭제)
@client.tree.command(name="데이터삭제", description="모든 개인 데이터를 영구 삭제합니다.")
async def slash_delete_data(interaction: discord.Interaction):
    author_id = interaction.user.id
    guild_id = str(interaction.guild.id) if interaction.guild else "dm"
    
    view = DeleteConfirmView(author_id, guild_id)
    
    await interaction.response.send_message(
        f"⚠️ **[{interaction.user.display_name}]**님, 정말로 모든 데이터를 영구 삭제하시겠습니까?\n"
        f"삭제되는 항목: `포인트`, `주식 자산`, `장비/인벤토리`, `출퇴근 기록` 등\n"
        f"🚨 **이 작업은 복구할 수 없습니다!**",
        view=view,
        ephemeral=False  # 퍼블릭 메시지로 보내야 타임아웃 시 정상 삭제 가능
    )
    # 슬래시 명령어의 original_response를 타임아웃용 message_obj로 활용하기 위해 할당
    try:
        view.message_obj = await interaction.original_response()
    except Exception:
        pass

slash_delete_data.onerror = handle_mod_command_error


# 5. 차단
@client.tree.command(name="차단", description="해당 유저를 서버에서 차단(밴)합니다.")
@app_commands.describe(member="대상 유저", reason="사유")
@app_commands.checks.has_permissions(ban_members=True)
async def ban_member(interaction: discord.Interaction, member: discord.Member, reason: str = "사유 없음"):
    if member.top_role >= interaction.user.top_role and interaction.guild.owner != interaction.user:
        await interaction.response.send_message("❌ 자신보다 권한이 높거나 같은 유저는 차단할 수 없습니다.", ephemeral=True)
        return

    try:
        await member.ban(reason=reason)
        await interaction.response.send_message(f"🔨 **{member}** 님을 서버에서 차단했습니다. (사유: {reason})")
        await send_mod_log(
            interaction.guild,
            "🔨 유저 차단",
            f"**대상:** {member.mention} (`{member.id}`)\n**관리자:** {interaction.user.mention}\n**사유:** {reason}"
        )
    except Exception as e:
        await interaction.response.send_message(f"❌ 차단 처리 중 오류가 발생했습니다: {e}", ephemeral=True)

ban_member.onerror = handle_mod_command_error


# 6. 차단해제
@client.tree.command(name="차단해제", description="차단된 유저의 ID를 입력하여 차단을 해제합니다.")
@app_commands.describe(user_id="해제할 유저의 디스코드 ID", reason="사유")
@app_commands.checks.has_permissions(ban_members=True)
async def unban_member(interaction: discord.Interaction, user_id: str, reason: str = "사유 없음"):
    try:
        user = await client.fetch_user(int(user_id))
        await interaction.guild.unban(user, reason=reason)
        await interaction.response.send_message(f"🔓 **{user}** 님의 차단이 해제되었습니다.")
        await send_mod_log(
            interaction.guild,
            "🔓 유저 차단 해제",
            f"**대상:** {user.mention} (`{user.id}`)\n**관리자:** {interaction.user.mention}\n**사유:** {reason}"
        )
    except ValueError:
        await interaction.response.send_message("❌ 올바른 유저 ID(숫자)를 입력해주세요.", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"❌ 차단 해제 중 오류가 발생했습니다. 올바른 ID인지 확인해주세요: {e}", ephemeral=True)

unban_member.onerror = handle_mod_command_error


# 7. 경고 (횟수 지정 가능: 기본 1회, 원하면 2회 이상 입력 가능)
@client.tree.command(name="경고", description="해당 유저에게 지정한 횟수만큼 경고를 부여합니다.")
@app_commands.describe(member="대상 유저", amount="부여할 경고 횟수 (기본값: 1)", reason="경고 사유")
@app_commands.checks.has_permissions(manage_roles=True)
async def warn_member(interaction: discord.Interaction, member: discord.Member, amount: int = 1, reason: str = "사유 없음"):
    if amount < 1:
        await interaction.response.send_message("❌ 경고 횟수는 1회 이상으로 입력해주세요.", ephemeral=True)
        return

    guild_id = str(interaction.guild.id)
    user_id = str(member.id)
    
    try:
        warn_key = f"warn:{guild_id}:{user_id}"
        # 지정한 횟수(amount)만큼 누적 증가
        for _ in range(amount):
            r.incr(warn_key)
        
        # 현재 최종 누적 횟수 안전하게 조회
        current_warns = int(r.get(warn_key) or 0)
        
        await interaction.response.send_message(f"⚠️ **{member}** 님에게 경고를 **{amount}회** 부여했습니다. (현재 누적 경고: {current_warns}회)")
        await send_mod_log(
            interaction.guild,
            "⚠️ 유저 경고 부여",
            f"**대상:** {member.mention} (`{member.id}`)\n**관리자:** {interaction.user.mention}\n**부여된 횟수:** +{amount}회\n**누적 경고:** {current_warns}회\n**사유:** {reason}"
        )
    except Exception as e:
        await interaction.response.send_message(f"❌ 경고 저장 중 데이터베이스 오류가 발생했습니다: {e}", ephemeral=True)

warn_member.onerror = handle_mod_command_error


# 8. 경고확인
@client.tree.command(name="경고확인", description="유저의 누적 경고 횟수를 확인합니다.")
@app_commands.describe(member="대상 유저 (기본값: 자기 자신)")
async def check_warns(interaction: discord.Interaction, member: discord.Member = None):
    target = member or interaction.user
    guild_id = str(interaction.guild.id)
    user_id = str(target.id)
    
    try:
        warn_key = f"warn:{guild_id}:{user_id}"
        current_warns = int(r.get(warn_key) or 0)
        
        await interaction.response.send_message(f"📌 **{target}** 님의 현재 경고 횟수는 **{current_warns}회**입니다.", ephemeral=True)
    except Exception as e:
        await interaction.response.send_message(f"❌ 경고 조회 중 데이터베이스 오류가 발생했습니다: {e}", ephemeral=True)

check_warns.onerror = handle_mod_command_error


# 9. 경고차감 (지정한 횟수만큼 차감)
@client.tree.command(name="경고차감", description="유저의 경고 횟수를 지정한 만큼 차감합니다.")
@app_commands.describe(member="대상 유저", amount="차감할 횟수 (기본값: 1)")
@app_commands.checks.has_permissions(manage_roles=True)
async def reduce_warns(interaction: discord.Interaction, member: discord.Member, amount: int = 1):
    if amount < 1:
        await interaction.response.send_message("❌ 차감할 횟수는 1회 이상으로 입력해주세요.", ephemeral=True)
        return

    guild_id = str(interaction.guild.id)
    user_id = str(member.id)
    
    try:
        warn_key = f"warn:{guild_id}:{user_id}"
        current_warns = int(r.get(warn_key) or 0)
        
        new_warns = max(0, current_warns - amount)
        r.set(warn_key, new_warns)
        
        await interaction.response.send_message(f"🛡️ **{member}** 님의 경고를 **{amount}회** 차감했습니다. (현재 경고: {new_warns}회)")
        await send_mod_log(
            interaction.guild,
            "🛡️ 경고 차감",
            f"**대상:** {member.mention} (`{member.id}`)\n**관리자:** {interaction.user.mention}\n**차감 횟수:** -{amount}회\n**변경 전:** {current_warns}회 → **변경 후:** {new_warns}회"
        )
    except Exception as e:
        await interaction.response.send_message(f"❌ 경고 차감 중 데이터베이스 오류가 발생했습니다: {e}", ephemeral=True)

reduce_warns.onerror = handle_mod_command_error


# 12. 슬로우
@client.tree.command(name="슬로우", description="현재 채널에 슬로우모션(채팅 쿨타임)을 설정합니다.")
@app_commands.describe(seconds="딜레이 시간 (초, 0 입력시 해제)")
@app_commands.checks.has_permissions(manage_channels=True)
async def slow_mode(interaction: discord.Interaction, seconds: int):
    if seconds < 0 or seconds > 21600:
        await interaction.response.send_message("❌ 0초에서 21600초(6시간) 사이로 설정해주세요.", ephemeral=True)
        return
    
    try:
        await interaction.channel.edit(slowmode_delay=seconds)
        if seconds == 0:
            await interaction.response.send_message("⏱️ 채널 슬로우모션이 해제되었습니다.")
        else:
            await interaction.response.send_message(f"⏱️ 현재 채널의 슬로우모션이 **{seconds}초**로 설정되었습니다.")
        await send_mod_log(interaction.guild, "⏱️ 슬로우모션 설정", f"**채널:** {interaction.channel.mention}\n**시간:** {seconds}초\n**관리자:** {interaction.user.mention}")
    except Exception as e:
        await interaction.response.send_message(f"❌ 슬로우 설정 실패: {e}", ephemeral=True)

slow_mode.onerror = handle_mod_command_error


# 13. 닉네임
@client.tree.command(name="닉네임", description="유저의 서버 닉네임을 변경합니다.")
@app_commands.describe(member="대상 유저", nickname="변경할 닉네임 (비워두면 초기화)")
@app_commands.checks.has_permissions(manage_nicknames=True)
async def change_nickname(interaction: discord.Interaction, member: discord.Member, nickname: str = None):
    try:
        await member.edit(nick=nickname)
        if nickname:
            await interaction.response.send_message(f"✏️ **{member}** 님의 닉네임을 **{nickname}**(으)로 변경했습니다.")
        else:
            await interaction.response.send_message(f"✏️ **{member}** 님의 닉네임을 초기화했습니다.")
        await send_mod_log(
            interaction.guild,
            "✏️ 닉네임 변경",
            f"**대상:** {member.mention} (`{member.id}`)\n**변경 닉네임:** {nickname or '기본값'}\n**관리자:** {interaction.user.mention}"
        )
    except Exception as e:
        await interaction.response.send_message(f"❌ 닉네임 변경 실패: {e}", ephemeral=True)

change_nickname.onerror = handle_mod_command_error

# 🗑️ 메시지 삭제 로그 기록 이벤트
@client.event
async def on_message_delete(message):
    # 봇 자신의 메시지나 DM(개인 메시지)은 무시
    if message.author.bot or not message.guild:
        return

    # 내용이 없고 첨부파일(이미지 등)만 있었던 경우 처리
    content = message.content if message.content else "*(텍스트 없음 - 이미지 또는 임베드)*"
    if len(content) > 1000:
        content = content[:1000] + "... (이하 생략)"

    # 첨부파일 링크가 있다면 함께 표시
    attachments_info = ""
    if message.attachments:
        urls = [a.url for a in message.attachments]
        attachments_info = f"\n📎 **첨부파일**: {', '.join(urls)}"

    await send_chat_log(
        message.guild,
        "🗑️ 메시지 삭제 감지",
        f"**작성자**: {message.author.mention} (`{message.author.name}`)\n"
        f"**채널**: {message.channel.mention}\n"
        f"**삭제된 내용**:\n```{content}```{attachments_info}",
        color=discord.Color.red()
    )

# ✏️ 메시지 수정 로그 기록 이벤트
@client.event
async def on_message_edit(before, after):
    # 봇 메시지, DM, 또는 내용 변화가 없는 경우(링크 미리보기 임베드 생성 등) 무시
    if before.author.bot or not before.guild:
        return
    if before.content == after.content:
        return

    before_text = before.content if before.content else "*(내용 없음)*"
    after_text = after.content if after.content else "*(내용 없음)*"

    if len(before_text) > 500:
        before_text = before_text[:500] + "..."
    if len(after_text) > 500:
        after_text = after_text[:500] + "..."

    await send_chat_log(
        before.guild,
        "✏️ 메시지 수정 감지",
        f"**작성자**: {before.author.mention} (`{before.author.name}`)\n"
        f"**채널**: {before.channel.mention} ([메시지로 이동]({after.jump_url}))\n\n"
        f"**수정 전**:\n```{before_text}```\n"
        f"**수정 후**:\n```{after_text}```",
        color=discord.Color.orange()
    )

# 👑 유저가 프리미엄 역할을 얻었을 때(패트리온 연동 포함) 개발자에게 DM 알림
@client.event
async def on_member_update(before, after):
    # 역할이 추가되었는지 확인
    before_roles = set(before.roles)
    after_roles = set(after.roles)
    added_roles = after_roles - before_roles
    
    for role in added_roles:
        if role.name == "PREMIUM-user":
            developer_id = int(os.environ.get("DEVELOPER_ID", 833473620466204672))  # 개발자 유저 ID
            try:
                owner = await client.fetch_user(developer_id)
                if owner:
                    embed = discord.Embed(
                        title="💰 [TOKI] 패트리온 후원/프리미엄 획득 감지",
                        description=f"유저가 패트리온 연동 등을 통해 프리미엄 역할을 획득했습니다!",
                        color=discord.Color.gold(),
                        timestamp=discord.utils.utcnow()
                    )
                    embed.add_field(name="유저 정보", value=f"{after.mention} (`{after.name}`, ID: `{after.id}`)", inline=False)
                    embed.add_field(name="적용 서버", value=f"{after.guild.name} (`{after.guild.id}`)", inline=False)
                    embed.set_footer(text="TOKI Bot 프리미엄 모니터링 시스템")

                    await owner.send(embed=embed)
            except Exception as e:
                print(f"프리미엄 역할 획득 DM 알림 전송 오류: {e}")

# 🔊 음성채팅 활동량(접속 시간) 측정 이벤트
voice_sessions = {} # { (guild_id, user_id): start_timestamp }

# 🔊 음성채팅 활동량 측정 및 채널 로그 통합 이벤트
@client.event
async def on_voice_state_update(member, before, after):
    if member.bot or not member.guild:
        return
        
    guild_id = str(member.guild.id)
    user_id = str(member.id)
    key_tuple = (guild_id, user_id)
    current_time = time.time()

    # 1. 음성 채널에 새로 입장한 경우
    if after.channel and not before.channel:
        voice_sessions[key_tuple] = current_time
        await send_voice_log(
            member.guild,
            "🔊 음성 채널 입장",
            f"**유저**: {member.mention} (`{member.name}`)\n**채널**: {after.channel.name}",
            color=discord.Color.green()
        )
        
    # 2. 음성 채널에서 완전히 나간 경우 (퇴장)
    elif before.channel and not after.channel:
        duration_str = "시간 측정 불가"
        duration_seconds = 0
        if key_tuple in voice_sessions:
            start_time = voice_sessions.pop(key_tuple)
            duration_seconds = int(current_time - start_time)
            if duration_seconds > 0:
                # 📊 활동량(초) 누적 저장 로직
                from datetime import datetime
                today_date = datetime.now().strftime("%Y-%m-%d")
                voice_time_key = f"activity:voice:{guild_id}:{user_id}:{today_date}"
                r.incrby(voice_time_key, duration_seconds) # 음성 참여 시간(초) 누적
                r.expire(voice_time_key, 1209600) # 14일간 보관

                m, s = divmod(duration_seconds, 60)
                h, m = divmod(m, 60)
                if h > 0:
                    duration_str = f"{h}시간 {m}분 {s}초"
                elif m > 0:
                    duration_str = f"{m}분 {s}초"
                else:
                    duration_str = f"{s}초"
                    
        await send_voice_log(
            member.guild,
            "🔇 음성 채널 퇴장",
            f"**유저**: {member.mention} (`{member.name}`)\n**나간 채널**: {before.channel.name}\n⏱️ **체류 시간**: `{duration_str}`",
            color=discord.Color.red()
        )
        
    # 3. 다른 음성 채널로 이동한 경우
    elif before.channel and after.channel and before.channel.id != after.channel.id:
        await send_voice_log(
            member.guild,
            "🔀 음성 채널 이동",
            f"**유저**: {member.mention} (`{member.name}`)\n**이동**: `{before.channel.name}` ➔ `{after.channel.name}`",
            color=discord.Color.orange()
        )

# 인증 코드 저장용 딕셔너리 (여기서 딱 한 번만 선언)
active_verifications = {}

processed_messages = set()

user_message_logs = {}

# 유저별 타이머 시작 시간을 저장하는 딕셔너리
active_timers = {}

@client.event
async def on_message(message):
    if message.author == client.user:
        return

    if message.guild:
        r.set(f"guild_last_active:{message.guild.id}", time.time())
    
    lock_key = f"bot_lock:{message.id}"
    is_first = r.set(lock_key, "processed", nx=True, ex=5)
    if not is_first:
        return
    
    if message.id in processed_messages:
        return
    processed_messages.add(message.id)

    if len(processed_messages) > 100:
        processed_messages.clear()

    # 📊 프리미엄 유저 일일 및 주간 텍스트 채팅 활동량 카운트 기록
    if message.guild and not message.author.bot:
        from datetime import datetime
        user_id = str(message.author.id)
        guild_id = str(message.guild.id)
        today_date = datetime.now().strftime("%Y-%m-%d")
        
        chat_count_key = f"activity:chat:{guild_id}:{user_id}:{today_date}"
        r.incr(chat_count_key)
        r.expire(chat_count_key, 1209600)  # 14일간 보관 (주간 정산 대비)

    # ⚙️ 미인증 역할 설정 명령어 (&/미인증역할설정 [역할이름 또는 멘션])
    if message.content.startswith('&/미인증역할설정'):
        if not message.author.guild_permissions.manage_roles and not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `역할 관리` 권한이 필요합니다.")
            return

        args = message.content.split(maxsplit=1)
        if len(args) < 2:
            await message.reply("⚠️ 설정할 역할 이름이나 멘션을 입력해 주세요! (예: `&/미인증역할설정 미인증`)")
            return

        role_input = args[1].strip()
        guild_id = str(message.guild.id)
        
        gcfg = guild_config.setdefault(guild_id, {})
        gcfg["unverified_role"] = role_input
        save_guild_config()

        await message.reply(f"✅ 이 서버의 **미인증 역할**이 **[{role_input}]**(으)로 설정되었습니다!")
        return

    # ⚙️ 인증 역할 설정 명령어 (&/인증역할설정 [역할이름 또는 멘션])
    if message.content.startswith('&/인증역할설정'):
        if not message.author.guild_permissions.manage_roles and not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `역할 관리` 권한이 필요합니다.")
            return

        args = message.content.split(maxsplit=1)
        if len(args) < 2:
            await message.reply("⚠️ 설정할 역할 이름이나 멘션을 입력해 주세요! (예: `&/인증역할설정 인증됨`)")
            return

        role_input = args[1].strip()
        guild_id = str(message.guild.id)
        
        gcfg = guild_config.setdefault(guild_id, {})
        gcfg["verified_role"] = role_input
        save_guild_config()

        await message.reply(f"✅ 이 서버의 **인증 역할**이 **[{role_input}]**(으)로 설정되었습니다!")
        return

    # ⚙️ 미인증 역할 해제 명령어 (&/미인증역할해제)
    if message.content.startswith('&/미인증역할해제'):
        if not message.author.guild_permissions.manage_roles and not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `역할 관리` 권한이 필요합니다.")
            return

        guild_id = str(message.guild.id)
        gcfg = guild_config.setdefault(guild_id, {})
        
        if "unverified_role" in gcfg:
            del gcfg["unverified_role"]
            save_guild_config()
            await message.reply("✅ 이 서버의 **미인증 역할** 설정이 해제(초기화)되었습니다!")
        else:
            await message.reply("📌 설정된 미인증 역할이 없습니다.")
        return

    # ⚙️ 인증 역할 해제 명령어 (&/인증역할해제)
    if message.content.startswith('&/인증역할해제'):
        if not message.author.guild_permissions.manage_roles and not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `역할 관리` 권한이 필요합니다.")
            return

        guild_id = str(message.guild.id)
        gcfg = guild_config.setdefault(guild_id, {})
        
        if "verified_role" in gcfg:
            del gcfg["verified_role"]
            save_guild_config()
            await message.reply("✅ 이 서버의 **인증 역할** 설정이 해제(초기화)되었습니다!")
        else:
            await message.reply("📌 설정된 인증 역할이 없습니다.")
        return

    # ==================== 🛡️ 글자 수 및 도배 방지 시스템 ====================
    is_admin_or_mod = False
    if message.guild and hasattr(message.author, 'guild_permissions'):
        if message.author.guild_permissions.administrator or message.author.guild_permissions.manage_messages:
            is_admin_or_mod = True

    if message.guild and not is_admin_or_mod:
        user_id = message.author.id
        current_time = time.time()
        msg_length = len(message.content) # 메시지 글자 수
        
        if user_id not in user_message_logs:
            user_message_logs[user_id] = []
            
        # 최근 4초 동안 보낸 메시지 기록만 남김
        user_message_logs[user_id] = [log for log in user_message_logs[user_id] if current_time - log['time'] < 4.0]
        user_message_logs[user_id].append({'time': current_time, 'length': msg_length})
        
        total_messages = len(user_message_logs[user_id])
        total_chars = sum(log['length'] for log in user_message_logs[user_id])
        
        is_spam = False
        spam_reason = ""

        if msg_length > 800:
            is_spam = True
            spam_reason = "지나치게 긴 텍스트 반복 전송"
        elif total_messages >= 10:
            is_spam = True
            spam_reason = "짧은 시간 내 연속 메시지 전송"
        elif total_chars > 1500:
            is_spam = True
            spam_reason = "과도한 글자 수 테러 (텍스트 도배)"

        if is_spam:
            try:
                await message.delete()
                from datetime import timedelta
                
                # 안전하게 Member 객체 확인 후 타임아웃 적용
                if isinstance(message.author, discord.Member):
                    await message.author.timeout(timedelta(minutes=1), reason=f"자동 도배 방지: {spam_reason}")

                add_spam_record(message.author.id, message.guild.name, spam_reason)
                
                warn_msg = await message.channel.send(
                    f"🚨 {message.author.mention}님, **도배 방지 시스템**에 의해 차단되었습니다.\n"
                    f"📌 **사유**: {spam_reason} (메시지 삭제 및 1분 타임아웃)"
                )
                await discord.utils.sleep_until(discord.utils.utcnow() + discord.timedelta(seconds=5))
                await warn_msg.delete()
                
                await send_spam_log(
                    message.guild, 
                    "🚨 자동 도배 차단 기록", 
                    f"**대상**: {message.author.mention} ({message.author.name})\n**사유**: {spam_reason}"
                )
                return
            except Exception as e:
                print(f"도배 처리 중 오류 발생: {e}")
    # =========================================================================

# ==================== 🛡️ 인증 안 된 유저 명령어 차단 로직 ====================
    if message.content.startswith('&/'):
        allowed_commands = ['&/인증', '&/코드']
        is_allowed = any(message.content.startswith(cmd) for cmd in allowed_commands)
        
        if not is_allowed:
            has_permission = False
            
            # 1. 현재 서버에서 설정된 인증된 역할을 가지고 있는지 확인
            guild_id = str(message.guild.id)
            gcfg = guild_config.get(guild_id, {})
            verified_role_name = gcfg.get("verified_role", "Verified-user")
            
            verified_role = discord.utils.get(message.guild.roles, name=verified_role_name)
            if verified_role and verified_role in message.author.roles:
                has_permission = True
                
            # 2. 본 디스코드 서버(MAIN_GUILD_ID)에서 'Admin' 역할을 가지고 있는지 확인
            MAIN_GUILD_ID = 1565015387467419708  # 본 서버 ID
            main_guild = client.get_guild(MAIN_GUILD_ID)
            
            if main_guild:
                main_member = main_guild.get_member(message.author.id)
                if main_member:
                    if any(role.name == "Admin" for role in main_member.roles):
                        has_permission = True

            # 본 서버 Admin도 아니고, 현재 서버 인증(Verified-user)도 안 되어 있다면 차단
            if not has_permission:
                await message.reply(
                    f"❌ {message.author.mention}님, 채널 인증을 완료해야 봇 명령어를 사용할 수 있습니다!\n"
                    f"👉 먼저 **`&/인증`** 명령어를 입력해 인증을 진행해 주세요."
                )
                return
    # =========================================================================

# 🛡️ 2. 채널 인증 시작 명령어 (&/인증)
    if message.content == '&/인증':
        user = message.author
        print(f"[디버그] {user.name}님이 &/인증 명령어를 입력했습니다.")

        if user.id in active_verifications:
            await message.reply(f"⏳️ {user.mention}님, 이미 인증코드가 발급되어 있습니다! 기존 코드를 입력하거나 15초 뒤에 다시 시도해 주세요.")
            return
        
        active_verifications[user.id] = "PENDING"

        verified_role = discord.utils.get(message.guild.roles, name="Verified-user")
        if verified_role and verified_role in user.roles:
            await message.reply(f"✅ {user.mention}님, 이미 인증을 완료하셨습니다!")
            return

        code = str(random.randint(100000, 999999))
        active_verifications[user.id] = code

        notice_msg = await message.reply(
            f"🛡️ {user.mention}님! 아래의 인증 코드를 서버 채널에 입력해 주세요!\n"
            f"🔑 인증 코드: **`{code}`**\n"
            f"👉 입력 방법: **`&/코드 {code}`** (15초 후 메시지가 삭제됩니다)"
        )
        print(f"[디버그] 인증 메세지 전송 완료 (코드: {code}), 15초 대기 시작...")

        try:
            await asyncio.sleep(15)
            print(f"[디버그] 15초 경과, 메세지 삭제 시도 중...")
            await notice_msg.delete()
            print(f"[디버그] 메세지 삭제 성공!")
        except Exception as e:
            print(f"인증 메세지 삭제 오류: {e}")
        finally:
            if user.id in active_verifications and active_verifications[user.id] == code:
                del active_verifications[user.id]
                print(f"[디버그] active_verifications에서 {user.name} 데이터 정리 완료.")
        return

    # 🛡️ 3. 인증 코드 확인 명령어 (&/코드 [숫자])
    if message.content.startswith('&/코드'):
        user_id = message.author.id
        if user_id not in active_verifications:
            await message.reply("❌ 진행 중인 인증 요청이 없습니다. 먼저 `&/인증` 명령어를 입력해 주세요.")
            return

        args = message.content.split()
        if len(args) < 2:
            await message.reply("⚠️ 사용법: `&/코드 [인증번호 6자리]` (예: `&/코드 123456`)")
            return

        input_code = args[1]
        correct_code = active_verifications[user_id]

        if input_code == correct_code:
            guild = message.guild
            member = message.author
            
            guild_id = str(guild.id)
            gcfg = guild_config.get(guild_id, {})
            verified_role_name = gcfg.get("verified_role")
            unverified_role_name = gcfg.get("unverified_role")

            if not verified_role_name:
                await message.reply("❌ 이 서버에는 설정된 인증 역할이 없습니다. 관리자에게 `&/인증역할설정`을 요청하세요.")
                return

            verified_role = discord.utils.get(guild.roles, name=verified_role_name)
            none_role = discord.utils.get(guild.roles, name=unverified_role_name) if unverified_role_name else None

            if not verified_role:
                await message.reply(f"❌ 서버에 설정된 인증 역할(`{verified_role_name}`)이 실제로 존재하지 않습니다.")
                return

            try:
                await member.add_roles(verified_role, reason="인증 성공")
                if none_role and none_role in member.roles:
                    await member.remove_roles(none_role, reason="인증 완료로 미인증 역할 회수")

                del active_verifications[user_id]
                success_msg = await message.reply(f"🎉 축하합니다, {member.mention}님! **인증이 완료**되어 정식 멤버가 되셨습니다!")
                from datetime import timedelta
                await discord.utils.sleep_until(discord.utils.utcnow() + timedelta(seconds=15))
                try:
                    await message.delete()
                    await success_msg.delete()
                except:
                    pass
            except discord.Forbidden:
                await message.reply("❌ 봇의 권한이 부족하여 역할을 변경할 수 없습니다.")
        else:
            await message.reply("❌ 인증 코드가 일치하지 않습니다. 코드를 다시 확인해 주세요!")
        return
    
    # 1-2. 보유 주식 포트폴리오 조회 명령어 (&/내주식)
    if message.content == '&/내주식' or message.content == '&/보유주식':
        user = message.author
        user_id = str(user.id)
        data = get_user(message.guild.id, user_id)
        stocks = data.get("stocks", {})

        avatar_url = user.avatar.url if user.avatar else user.default_avatar.url
        embed = discord.Embed(
            title=f"📊 {user.display_name}님의 주식 포트폴리오",
            color=discord.Color.from_rgb(99, 102, 241)
        )
        embed.set_thumbnail(url=avatar_url)

        if not stocks:
            embed.description = "현재 보유 중인 주식이 없습니다. `&/매수 [종목] [수량]`으로 주식을 구매해 보세요!"
            await message.reply(embed=embed)
            return

        desc = ""
        total_portfolio_value = 0
        total_invested = 0

        for stock_name, info in stocks.items():
            shares = info.get("shares", 0)
            spent = info.get("total_spent", 0)
            if shares <= 0:
                continue

            current_price = STOCK_MARKET.get(stock_name, {}).get("price", 0)
            current_value = current_price * shares
            profit = current_value - spent
            profit_rate = (profit / spent * 100) if spent > 0 else 0

            total_portfolio_value += current_value
            total_invested += spent

            profit_emoji = "📈" if profit >= 0 else "📉"
            desc += f"• **{stock_name}**: `{shares:,}주` | 평가금액: **{current_value:,} 크레딧**\n  └ 손익: {profit_emoji} `{profit:+,} 크레딧` (`{profit_rate:+.2f}%`)\n"

        embed.description = desc
        total_profit = total_portfolio_value - total_invested
        total_profit_rate = (total_profit / total_invested * 100) if total_invested > 0 else 0

        embed.add_field(
            name="💰 총 주식 평가 자산",
            value=f"**{total_portfolio_value:,} 크레딧**\n총 손익: { '📈' if total_profit >= 0 else '📉' } `{total_profit:+,} 크레딧` (`{total_profit_rate:+.2f}%`)",
            inline=False
        )

        await message.reply(embed=embed)
        return

    # 1. 주식 시장 조회 명령어 (임베드 및 필드 분할 적용)
    if message.content == '&/주식' or message.content == '&/시장':
        
        embed = discord.Embed(
            title="📈 TOKI 모의주식 시장 현황",
            description=f"📃 **이번 시간 시장 뉴스**\n{current_news}\n\n실시간으로 변동되는 주요 종목 시세입니다.",
            color=discord.Color.from_rgb(99, 102, 241)
        )

        items = list(STOCK_MARKET.items())
        chunk_size = 10  # 한 필드당 최대 10개씩 종목을 나눔
        
        for i in range(0, len(items), chunk_size):
            chunk = items[i:i + chunk_size]
            market_desc = ""
            for name, info in chunk:
                rate = info.get("rate", 0.0)
                if rate > 0:
                    rate_str = f"🔴 `+{rate}%`"
                elif rate < 0:
                    rate_str = f"🔵 `{rate}%`"
                else:
                    rate_str = "⚪️ `0.0%`"

                market_desc += f"• **{name}** : **{info['price']:,} 크레딧** {rate_str}\n"
            
            # 여러 개의 필드로 나누어 추가 (글자 수 초과 방지)
            page_num = (i // chunk_size) + 1
            embed.add_field(name=f"📋 종목 리스트 ({page_num})", value=market_desc, inline=False)

        embed.set_footer(text="💡 주식을 사려면 `&/매수 [종목이름] [수량]`을 입력하세요!")

        await message.reply(embed=embed)
        return

    # 4. 풀매수 명령어 (&/풀매수 [종목])
    if message.content.startswith('&/풀매수'):
        args = message.content.split()
        if len(args) < 2:
            await message.reply("⚠️ 사용법: `&/풀매수 [종목이름]` (예: `&/풀매수 TOKI`)")
            return

        stock_name = args[1]
        if stock_name not in STOCK_MARKET:
            await message.reply("❌ 존재하지 않는 종목입니다! `&/주식`으로 목록을 확인해 주세요.")
            return

        user_id = str(message.author.id)
        data = get_user(message.guild.id, message.author.id)

        unit_price = STOCK_MARKET[stock_name]["price"]
        my_points = data['points']

        # 현재 잔액으로 살 수 있는 최대 주수 계산
        max_shares = my_points // unit_price

        if max_shares <= 0:
            await message.reply(f"❌ 크레딧이 부족하여 **[{stock_name}]** 주식을 1주도 살 수 없습니다! (보유: **{my_points:,} 크레딧**, 주가: **{unit_price:,} 크레딧**)")
            return

        total_cost = unit_price * max_shares

        # 크레딧 차감 및 주식 반영
        data['points'] -= total_cost

        if "stocks" not in data:
            data["stocks"] = {}
        if stock_name not in data["stocks"]:
            data["stocks"][stock_name] = {"shares": 0, "total_spent": 0}

        data["stocks"][stock_name]["shares"] += max_shares
        data["stocks"][stock_name]["total_spent"] += total_cost

        save_data()

        await message.reply(
            f"🚀 **[{stock_name}]** 전 재산 **풀매수** 완료!\n"
            f"🛒 구매 수량: **{max_shares:,}주**\n"
            f"💸 총 매수 금액: **{total_cost:,} 크레딧**\n"
            f"💰 남은 잔액: **{data['points']:,} 크레딧**"
        )

    # 5. 풀매도 명령어 (&/풀매도 [종목])
    if message.content.startswith('&/풀매도'):
        args = message.content.split()
        if len(args) < 2:
            await message.reply("⚠️ 사용법: `&/풀매도 [종목이름]` (예: `&/풀매도 TOKI`)")
            return

        stock_name = args[1]
        if stock_name not in STOCK_MARKET:
            await message.reply("❌ 존재하지 않는 종목입니다!")
            return

        # 🔒 ID를 명시적으로 문자열(str) 변환하여 데이터 조회
        guild_id = str(message.guild.id)
        user_id = str(message.author.id)
        data = get_user(guild_id, user_id)

        user_stocks = data.get("stocks", {})
        if stock_name not in user_stocks or user_stocks[stock_name].get("shares", 0) <= 0:
            await message.reply(f"❌ 보유 중인 **[{stock_name}]** 주식이 없습니다!")
            return

        amount = user_stocks[stock_name]["shares"]
        unit_price = STOCK_MARKET[stock_name]["price"]
        total_revenue = unit_price * amount
        spent = user_stocks[stock_name].get("total_spent", 0)

        data['points'] += total_revenue
        net_profit = total_revenue - spent
        profit_emoji = "📈" if net_profit >= 0 else "📉"

        # 전량 매도이므로 보유 주식 목록에서 제거
        del data["stocks"][stock_name]
        save_data()

        await message.reply(
            f"🔥 **[{stock_name}]** 보유 주식 **전량 풀매도** 완료!\n"
            f"🤝 매도 수량: **{amount:,}주**\n"
            f"💰 총 회수 금액: **{total_revenue:,} 크레딧** {profit_emoji}\n"
            f"📊 최종 실현 손익: **{net_profit:+,} 크레딧**"
        )
        return

    # 2. 주식 매수 명령어 (&/매수 [종목] [수량])
    if message.content.startswith('&/매수') and not message.content.startswith('&/풀매수'):
        args = message.content.split()
        if len(args) < 3 or not args[2].isdigit():
            await message.reply("⚠️ 사용법: `&/매수 [종목이름] [수량]` (예: `&/매수 TOKI 10`)")
            return

        stock_name = args[1]
        amount = int(args[2])

        if stock_name not in STOCK_MARKET:
            await message.reply("❌ 존재하지 않는 종목입니다! `&/주식`으로 목록을 확인해 주세요.")
            return

        if amount <= 0:
            await message.reply("⚠️ 주식은 1주 이상부터 매수할 수 있습니다.")
            return

        user_id = str(message.author.id)
        data = get_user(message.guild.id, message.author.id)

        unit_price = STOCK_MARKET[stock_name]["price"]
        total_cost = unit_price * amount

        # 잔액 확인
        if data['points'] < total_cost:
            await message.reply(f"❌ 크레딧이 부족합니다! (필요: **{total_cost:,} 크레딧** / 보유: **{data['points']:,} 크레딧**)")
            return

        # 크레딧 차감 및 주식 보유량 반영
        data['points'] -= total_cost

        if "stocks" not in data:
            data["stocks"] = {}
        if stock_name not in data["stocks"]:
            data["stocks"][stock_name] = {"shares": 0, "total_spent": 0}

        data["stocks"][stock_name]["shares"] += amount
        data["stocks"][stock_name]["total_spent"] += total_cost

        save_data()

        await message.reply(
            f"🛒 **[{stock_name}]** 주식 **{amount:,}주** 매수 완료!\n"
            f"💸 총 매수 금액: **{total_cost:,} 크레딧**\n"
            f"💰 남은 잔액: **{data['points']:,} 크레딧**"
        )
        return

    # 3. 주식 일반 매도 명령어 (&/매도 [종목] [수량 또는 전부])
    if message.content.startswith('&/매도') and not message.content.startswith('&/풀매도'):
        args = message.content.split()
        if len(args) < 3:
            await message.reply("⚠️ 사용법: `&/매도 [종목이름] [수량]` 또는 `&/매도 [종목이름] 전부` (예: `&/매도 TOKI 5` 또는 `&/매도 TOKI 전부`)")
            return

        stock_name = args[1]
        if stock_name not in STOCK_MARKET:
            await message.reply("❌ 존재하지 않는 종목입니다! `&/주식`으로 목록을 확인해 주세요.")
            return

        # 🔒 ID를 명시적으로 문자열(str) 변환하여 데이터 조회
        guild_id = str(message.guild.id)
        user_id = str(message.author.id)
        data = get_user(guild_id, user_id)

        user_stocks = data.get("stocks", {})
        if stock_name not in user_stocks or user_stocks[stock_name].get("shares", 0) <= 0:
            await message.reply(f"❌ 보유 중인 **[{stock_name}]** 주식이 없습니다!")
            return

        current_shares = user_stocks[stock_name]["shares"]

        # 수량 파싱 ('전부' 또는 숫자)
        if args[2] in ["전부", "다팔아", "all"]:
            amount = current_shares
        elif args[2].isdigit():
            amount = int(args[2])
            if amount <= 0:
                await message.reply("⚠️ 매도 수량은 1주 이상이어야 합니다.")
                return
            if amount > current_shares:
                await message.reply(f"❌ 보유 수량이 부족합니다! (현재 보유: **{current_shares:,}주**)")
                return
        else:
            await message.reply("⚠️ 올바른 수량을 입력해주세요. (예: `10` 또는 `전부`)")
            return

        unit_price = STOCK_MARKET[stock_name]["price"]
        total_revenue = unit_price * amount

        # 평균 매입가 비율에 따른 총 투입 비용 차감 계산
        old_spent = user_stocks[stock_name].get("total_spent", 0)
        spent_reduction = int((old_spent / current_shares) * amount) if current_shares > 0 else old_spent

        # 크레딧 지급 및 주식 보유량 차감
        data['points'] += total_revenue
        data["stocks"][stock_name]["shares"] -= amount
        data["stocks"][stock_name]["total_spent"] -= spent_reduction

        # 손익 계산
        net_profit = total_revenue - spent_reduction
        profit_emoji = "📈" if net_profit >= 0 else "📉"

        # 주식을 모두 팔았다면 목록에서 깔끔하게 삭제
        if data["stocks"][stock_name]["shares"] <= 0:
            del data["stocks"][stock_name]

        save_data()

        await message.reply(
            f"🤝 **[{stock_name}]** 주식 **{amount:,}주** 매도 완료!\n"
            f"💰 총 회수 금액: **{total_revenue:,} 크레딧** {profit_emoji}\n"
            f"📊 이번 거래 손익: **{net_profit:+,} 크레딧**\n"
            f"💰 남은 잔액: **{data['points']:,} 크레딧**"
        )
        return

    # '&/안녕' 명령어
    if message.content == '&/안녕':
        await message.reply(f'{message.author.mention}님, 불러주셔서 감사합니다! 오늘도 좋은 하루 되세요~')

    # '&/소개' 명령어
    if message.content == '&/소개':
        await message.reply('저는 파이썬으로 만들어진 디스코드 봇입니다!')

    # '&/핑' 명령어
    if message.content == '&/핑':
        await message.reply(f'퐁! {message.author.mention}님, 봇이 잘 작동 중입니다.')

    # 1. '&/청소' 명령어 (관리자 전용)
    if message.content.startswith('&/청소'):
        if not bot_config.get("clean", True):
            await message.reply("❌️ 이 명령어는 현재 해당 서버 관리자에 의해 **비활성화**되어 있습니다.")
            return

        if not message.author.guild_permissions.manage_messages:
            await message.reply("❌ 이 명령어를 사용하려면 `메시지 관리` 권한이 필요합니다.")
            return

        args = message.content.split()
        if len(args) < 2 or not args[1].isdigit():
            await message.reply("⚠️ 삭제할 메시지 개수를 숫자로 입력해 주세요! (예: `&/청소 10`)")
            return

        amount = int(args[1])
        if amount < 1 or amount > 100:
            await message.reply("⚠️ 한 번에 1개 이상 100개 이하의 메시지만 삭제할 수 있습니다.")
            return

        try:
            deleted = await message.channel.purge(limit=amount + 1)
            confirm_msg = await message.channel.send(f"🧹 **{len(deleted) - 1}개**의 메시지를 성공적으로 삭제했습니다!")
            await confirm_msg.delete(delay=3)
            
            # 📝 모더레이션 로그 기록
            await send_mod_log(
                message.guild,
                "🧹 메시지 청소",
                f"**채널:** {message.channel.mention}\n**관리자:** {message.author.mention} (`{message.author.id}`)\n**삭제 개수:** {len(deleted) - 1}개"
            )
        except discord.Forbidden:
            await message.channel.send("❌ 봇에게 `메시지 관리` 권한이 부족하여 메시지를 지울 수 없습니다.")
        except discord.HTTPException as e:
            await message.channel.send(f"❌ 메시지 삭제 중 오류가 발생했습니다: {e}")

    # 🛡️ 강퇴 명령어
    if message.content.startswith('&/강퇴'):
        if not message.author.guild_permissions.kick_members:
            await message.reply("❌ 이 명령어를 사용하려면 `멤버 추방` 권한이 필요합니다.")
            return

        # 멘션된 유저 확인
        if not message.mentions:
            await message.reply("⚠️ 강퇴할 유저를 멘션해 주세요! (예: `&/강퇴 @유저이유 사유`)")
            return

        target_member = message.mentions[0]
        
        # 사유 추출 (멘션 이후의 텍스트)
        args = message.content.split()
        reason = " ".join(args[2:]) if len(args) > 2 else "사유 없음"

        try:
            await target_member.kick(reason=reason)
            await send_mod_log(message.guild, "🥾 멤버 강퇴 기록", f"**대상**: {target_member.mention} ({target_member.name})\n**관리자**: {message.author.mention}\n**사유**: {reason}")
            await message.reply(f"👢 **{target_member.display_name}**님을 강퇴했습니다.\n📝 **사유**: {reason}")
        except discord.Forbidden:
            await message.reply("❌ 봇의 권한이 부족하여 해당 유저를 강퇴할 수 없습니다. (봇의 역할 위치를 확인해 주세요)")
        except discord.HTTPException as e:
            await message.reply(f"❌ 강퇴 중 오류가 발생했습니다: {e}")
        return

    # 🔨 차단 명령어
    if message.content.startswith('&/차단'):
        if not message.author.guild_permissions.ban_members:
            await message.reply("❌ 이 명령어를 사용하려면 `멤버 차단` 권한이 필요합니다.")
            return

        if not message.mentions:
            await message.reply("⚠️ 차단할 유저를 멘션해 주세요! (예: `&/차단 @유저 사유`)")
            return

        target_member = message.mentions[0]
        args = message.content.split()
        reason = " ".join(args[2:]) if len(args) > 2 else "사유 없음"

        try:
            await target_member.ban(reason=reason)
            await message.reply(f"🔨 **{target_member.display_name}**님을 영구 차단했습니다.\n📝 **사유**: {reason}")
            
            # 📝 모더레이션 로그 기록
            await send_mod_log(
                message.guild,
                "🔨 유저 차단",
                f"**대상:** {target_member.mention} (`{target_member.id}`)\n**관리자:** {message.author.mention}\n**사유:** {reason}"
            )
        except discord.Forbidden:
            await message.reply("❌ 봇의 권한이 부족하여 해당 유저를 차단할 수 없습니다.")
        except discord.HTTPException as e:
            await message.reply(f"❌ 차단 중 오류가 발생했습니다: {e}")
        return

    # 🔓 차단 해제 명령어 (&/차단해제 [유저ID])
    if message.content.startswith('&/차단해제') or message.content.startswith('&/언밴'):
        if not message.author.guild_permissions.ban_members:
            await message.reply("❌ 이 명령어를 사용하려면 `멤버 차단` 권한이 필요합니다.")
            return

        args = message.content.split()
        if len(args) < 2:
            await message.reply("⚠️ 차단 해제할 유저의 ID를 입력해 주세요! (예: `&/차단해제 123456789012345678`)")
            return

        target_id = args[1]
        try:
            user_id = int(target_id)
            # 밴 리스트에서 해당 유저를 조회
            ban_entry = await message.guild.fetch_ban(discord.Object(id=user_id))
            
            await message.guild.unban(ban_entry.user, reason=f"관리자 {message.author}에 의한 차단 해제")
            await message.reply(f"🔓 **{ban_entry.user.name}**님의 차단이 성공적으로 해제되었습니다.")
            
            # 📝 모더레이션 로그 기록
            await send_mod_log(
                message.guild,
                "🔓 유저 차단 해제 (언밴)",
                f"**대상:** {ban_entry.user.name} (`{ban_entry.user.id}`)\n**관리자:** {message.author.mention}"
            )
        except ValueError:
            await message.reply("❌ 올바른 유저 ID 숫자 형식으로 입력해 주세요.")
        except discord.NotFound:
            await message.reply("❌ 해당 유저를 차단 목록에서 찾을 수 없습니다. (이미 해제되었거나 잘못된 ID입니다.)")
        except discord.Forbidden:
            await message.reply("❌ 봇의 권한이 부족하여 차단을 해제할 수 없습니다.")
        except discord.HTTPException as e:
            await message.reply(f"❌ 차단 해제 중 오류가 발생했습니다: {e}")
        return

    # 📉 경고 차감 명령어 (&/경고차감 [유저멘션] [횟수 또는 전부])
    if message.content.startswith('&/경고차감') or message.content.startswith('&/경고해제'):
        if not message.author.guild_permissions.manage_messages:
            await message.reply("❌ 이 명령어를 사용하려면 `메시지 관리` 권한이 필요합니다.")
            return

        if not message.mentions:
            await message.reply("⚠️ 경고를 차감할 유저를 멘션해 주세요! (예: `&/경고차감 @유저 1` 또는 폭넓게 `&/경고차감 @유저 전부`)")
            return

        target_member = message.mentions[0]
        guild_id = str(message.guild.id)
        user_id = str(target_member.id)
        warn_key = f"warn:{guild_id}:{user_id}"
        
        current_warns = int(r.get(warn_key) or 0)
        if current_warns <= 0:
            await message.reply(f"📌 **{target_member.display_name}**님은 현재 누적된 경고가 없습니다.")
            return

        args = message.content.split()
        if len(args) < 3:
            decrease_count = 1
        elif args[2] in ["전부", "다", "all"]:
            decrease_count = current_warns
        elif args[2].isdigit():
            decrease_count = int(args[2])
        else:
            await message.reply("⚠️ 올바른 차감 횟수를 입력해 주세요. (예: `1` 또는 `전부`)")
            return

        new_warns = max(0, current_warns - decrease_count)
        r.set(warn_key, new_warns)

        await message.reply(
            f"✅ **[{target_member.display_name}]**님의 경고가 차감되었습니다.\n"
            f"📉 차감된 경고: `{decrease_count}회`\n"
            f"📌 **현재 남은 경고**: `{new_warns}회`"
        )
        
        # 📝 모더레이션 로그 기록
        await send_mod_log(
            message.guild,
            "🛡️ 경고 차감",
            f"**대상:** {target_member.mention} (`{target_member.id}`)\n**관리자:** {message.author.mention}\n**차감 횟수:** -{decrease_count}회\n**변경 전:** {current_warns}회 → **변경 후:** {new_warns}회"
        )
        return

    # ⚠️ 경고 부여 명령어 (&/경고 [유저멘션] [추가횟수(선택)] [사유])
    if message.content.startswith('&/경고') and not message.content.startswith('&/경고확인') and not message.content.startswith('&/경고차감') and not message.content.startswith('&/경고해제'):
        if not message.author.guild_permissions.manage_messages:
            await message.reply("❌ 이 명령어를 사용하려면 `메시지 관리` 권한이 필요합니다.")
            return

        if not message.mentions:
            await message.reply("⚠️ 경고를 줄 유저를 멘션해 주세요!\n👉 **사용법**: `&/경고 @유저 [횟수(선택)] [사유]`")
            return

        target_member = message.mentions[0]
        guild_id = str(message.guild.id)
        user_id = str(target_member.id)
        warn_key = f"warn:{guild_id}:{user_id}"

        args = message.content.split()
        add_count = 1
        reason_start_idx = 2

        if len(args) > 2 and args[2].isdigit():
            add_count = int(args[2])
            reason_start_idx = 3

        for _ in range(add_count):
            r.incr(warn_key)
            
        current_warns = int(r.get(warn_key) or 0)
        reason = " ".join(args[reason_start_idx:]) if len(args) > reason_start_idx else "사유 없음"

        await message.reply(
            f"⚠️ **[{target_member.display_name}]**님에게 경고가 부과되었습니다.\n"
            f"📈 추가된 경고: `+{add_count}회`\n"
            f"📌 **현재 누적 경고**: `{current_warns}회`\n"
            f"📝 **사유**: {reason}"
        )
        
        # 📝 모더레이션 로그 기록
        await send_mod_log(
            message.guild,
            "⚠️ 유저 경고 부여",
            f"**대상:** {target_member.mention} (`{target_member.id}`)\n**관리자:** {message.author.mention}\n**부여된 횟수:** +{add_count}회\n**누적 경고:** {current_warns}회\n**사유:** {reason}"
        )
        return

    # 📋 경고 확인 명령어 (&/경고확인)
    if message.content.startswith('&/경고확인'):
        target_member = message.mentions[0] if message.mentions else message.author
        guild_id = str(message.guild.id)
        user_id = str(target_member.id)
        warn_key = f"warn:{guild_id}:{user_id}"
        
        current_warns = int(r.get(warn_key) or 0)
        await message.reply(f"📊 **{target_member.display_name}**님의 현재 누적 경고는 **`{current_warns}회`** 입니다.")
        return

    # 🔒 채널 잠금 명령어
    if message.content == '&/잠금' or message.content == '&/채널잠금':
        if not message.author.guild_permissions.manage_channels:
            await message.reply("❌ 이 명령어를 사용하려면 `채널 관리` 권한이 필요합니다.")
            return

        if isinstance(message.channel, discord.Thread):
            await message.reply("❌️ 스레드 채널에서는 잠금 명령어를 사용할 수 없습니다. 일반 텍스트 채널에서 입력해주세요!")
            return

        try:
            overwrite = message.channel.overwrites_for(message.guild.default_role)
            
            if overwrite.send_messages is False:
                await message.reply("❌ 이 채널은 이미 잠겨 있습니다.")
                return

            overwrite.send_messages = False
            await message.channel.set_permissions(message.guild.default_role, overwrite=overwrite)
            
            await message.reply("🔒 **이 채널이 잠금 처리되었습니다.** 관리자 외에는 메시지를 보낼 수 없습니다.")
            
            # 📝 모더레이션 로그 기록
            await send_mod_log(
                message.guild,
                "🔒 채널 잠금",
                f"**채널:** {message.channel.mention}\n**관리자:** {message.author.mention}"
            )
        except discord.Forbidden:
            await message.reply("❌ 봇의 권한이 부족하여 채널 권한을 수정할 수 없습니다.")
        except discord.HTTPException as e:
            await message.reply(f"❌ 채널 잠금 중 오류가 발생했습니다: {e}")
        return

    # 🔓 채널 잠금 해제 명령어
    if message.content == '&/잠금해제' or message.content == '&/채널해제':
        if not message.author.guild_permissions.manage_channels:
            await message.reply("❌ 이 명령어를 사용하려면 `채널 관리` 권한이 필요합니다.")
            return
        
        if isinstance(message.channel, discord.Thread):
            await message.reply("❌️ 스레드 채널에서는 잠금 해제 명령어를 사용할 수 없습니다. 일반 텍스트 채널에서 입력해주세요!")
            return

        try:
            overwrite = message.channel.overwrites_for(message.guild.default_role)
            
            if overwrite.send_messages is not False:
                await message.reply("❌ 이 채널은 이미 잠금이 해제되어 있습니다.")
                return

            overwrite.send_messages = None
            await message.channel.set_permissions(message.guild.default_role, overwrite=overwrite)
            
            await message.reply("🔓 **채널 잠금이 해제되었습니다.** 다시 정상적인 대화가 가능합니다.")
            
            # 📝 모더레이션 로그 기록
            await send_mod_log(
                message.guild,
                "🔓 채널 잠금 해제",
                f"**채널:** {message.channel.mention}\n**관리자:** {message.author.mention}"
            )
        except discord.Forbidden:
            await message.reply("❌ 봇의 권한이 부족하여 채널 권한을 수정할 수 없습니다.")
        except discord.HTTPException as e:
            await message.reply(f"❌ 채널 잠금 해제 중 오류가 발생했습니다: {e}")
        return
    
    # 🔇 타임아웃 (뮤트) 텍스트 명령어
    if message.content.startswith('&/뮤트'):
        if not message.author.guild_permissions.moderate_members and not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `멤버 타임아웃(뮤트)` 권한이 필요합니다.")
            return

        if not message.mentions:
            await message.reply("⚠️ 뮤트할 유저를 멘션해 주세요! (예: `&/뮤트 @유저 10m 사유`)")
            return

        target_member = message.mentions[0]
        args = message.content.split()
        
        if len(args) < 3:
            await message.reply("⚠️ 뮤트 시간을 입력해 주세요! (예: `5m` = 5분, `1h` = 1시간)")
            return

        time_str = args[2]
        reason = " ".join(args[3:]) if len(args) > 3 else "사유 없음"

        # 시간 단위 파싱
        seconds = 0
        if time_str.endswith('s'):
            seconds = int(time_str[:-1])
        elif time_str.endswith('m'):
            seconds = int(time_str[:-1]) * 60
        elif time_str.endswith('h'):
            seconds = int(time_str[:-1]) * 3600
        elif time_str.endswith('d'):
            seconds = int(time_str[:-1]) * 86400
        else:
            await message.reply("⚠️ 시간 단위를 올바르게 입력해 주세요! (예: `10s`, `5m`, `2h`, `1d`)")
            return

        try:
            from datetime import timedelta
            duration = timedelta(seconds=seconds)
            await target_member.timeout(duration, reason=reason)
            await message.reply(f"🔇 **{target_member.display_name}**님을 `{time_str}` 동안 타임아웃 처리했습니다.\n📝 **사유**: {reason}")
            
            # 모더레이션 로그 연동 추가
            await send_mod_log(
                message.guild,
                "🔇 유저 뮤트 (타임아웃)",
                f"**대상:** {target_member.mention} (`{target_member.id}`)\n**관리자:** {message.author.mention}\n**기간:** {time_str}\n**사유:** {reason}"
            )
        except discord.Forbidden:
            await message.reply("❌ 봇의 권한이 부족하여 해당 유저를 뮤트할 수 없습니다.")
        except discord.HTTPException as e:
            await message.reply(f"❌ 타임아웃 처리 중 오류가 발생했습니다: {e}")
        return

    # 🔊 타임아웃 해제 (언뮤트) 명령어
    if message.content.startswith('&/언뮤트'):
        if not message.author.guild_permissions.moderate_members and not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `멤버 타임아웃(뮤트)` 권한이 필요합니다.")
            return

        if not message.mentions:
            await message.reply("⚠️ 언뮤트할 유저를 멘션해 주세요! (예: `&/언뮤트 @유저`)")
            return

        target_member = message.mentions[0]

        try:
            await target_member.timeout(None, reason="관리자에 의한 뮤트 해제")
            await message.reply(f"🔊 **{target_member.display_name}**님의 타임아웃이 해제되었습니다!")
            
            # 📝 모더레이션 로그 기록
            await send_mod_log(
                message.guild,
                "🔊 유저 뮤트 해제",
                f"**대상:** {target_member.mention} (`{target_member.id}`)\n**관리자:** {message.author.mention}"
            )
        except discord.Forbidden:
            await message.reply("❌ 봇의 권한이 부족합니다.")
        except discord.HTTPException as e:
            await message.reply(f"❌ 처리 중 오류가 발생했습니다: {e}")
        return
    
    # 🔕 슬로우모션 명령어
    if message.content.startswith('&/슬로우'):
        if not message.author.guild_permissions.manage_channels:
            await message.reply("❌ 이 명령어를 사용하려면 `채널 관리` 권한이 필요합니다.")
            return

        args = message.content.split()
        if len(args) < 2 or not args[1].isdigit():
            await message.reply("⚠️ 딜레이 시간을 초 단위로 입력해 주세요! (예: `&/슬로우 5` / 해제하려면 `&/슬로우 0`)")
            return

        seconds = int(args[1])
        if seconds < 0 or seconds > 21600:
            await message.reply("⚠️ 슬로우모션 시간은 0초에서 21600초(6시간) 사이여야 합니다.")
            return

        try:
            await message.channel.edit(slowmode_delay=seconds)
            if seconds == 0:
                await message.reply("🔕 이 채널의 **슬로우모션이 해제**되었습니다.")
            else:
                await message.reply(f"🔕 이 채널에 **{seconds}초**의 슬로우모션이 설정되었습니다.")
                
            # 📝 모더레이션 로그 기록
            await send_mod_log(
                message.guild,
                "⏱️ 슬로우모션 설정",
                f"**채널:** {message.channel.mention}\n**시간:** {seconds}초\n**관리자:** {message.author.mention}"
            )
        except discord.Forbidden:
            await message.reply("❌ 봇에게 `채널 관리` 권한이 없습니다.")
        except discord.HTTPException as e:
            await message.reply(f"❌ 설정 중 오류가 발생했습니다: {e}")
        return

    # [1] 금지어 자동 검열 시스템 (Redis 경고 연동으로 수정)
    BAD_WORDS = [
        "ㄴㄱㅁ", "개새끼", "애미", "애비", "시발년", 
        "시발련", "느개미", "씨발련", "씨발년", "씨발놈", 
        "시발놈", "씨발롬", "시발롬", "씨발", "시발"
    ]

    if not message.author.bot and not message.author.guild_permissions.administrator:
        if any(word in message.content for word in BAD_WORDS):
            try:
                await message.delete()  # 메시지 즉시 삭제
                
                guild_id = str(message.guild.id)
                user_id = str(message.author.id)
                warn_key = f"warn:{guild_id}:{user_id}"
                
                # Redis 경고 1회 증가
                r.incr(warn_key)
                current_warns = int(r.get(warn_key) or 0)

                warning_msg = await message.channel.send(
                    f"⚠️ {message.author.mention}님, 해당 채널에서 **사용이 금지된 단어**가 감지되어 메시지가 삭제되었습니다.\n"
                    f"📌 **현재 누적 경고**: `{current_warns}회`"
                )
                await discord.utils.sleep_until(discord.utils.utcnow() + discord.timedelta(seconds=5))
                await warning_msg.delete()
                
                # 모더레이션 로그 기록
                await send_mod_log(
                    message.guild,
                    "🚨 금지어 사용 감지",
                    f"**대상:** {message.author.mention} (`{message.author.id}`)\n**누적 경고:** {current_warns}회\n**내용:** `{message.content}`"
                )
            except Exception as e:
                print(f"금지어 처리 오류: {e}")
            return

    # 📊 서버 정보 확인 명령어
    if message.content == '&/서버정보' or message.content == '&/서버':
        guild = message.guild
        
        embed = discord.Embed(
            title=f"🏰 {guild.name} 서버 정보",
            description=f"서버 고유 ID: `{guild.id}`",
            color=discord.Color.blue()
        )
        if guild.icon:
            embed.set_thumbnail(url=guild.icon.url)
            
        embed.add_field(name="👑 서버 주인", value=f"{guild.owner.mention}", inline=True)
        embed.add_field(name="📅 서버 생성일", value=f"<t:{int(guild.created_at.timestamp())}:D>", inline=True)
        embed.add_field(name="👥 총 멤버 수", value=f"{guild.member_count}명", inline=True)
        embed.add_field(name="💬 채널 수", value=f"텍스트 {len(guild.text_channels)}개 / 음성 {len(guild.voice_channels)}개", inline=True)
        
        await message.reply(embed=embed)
        return

    # 👤 유저 프로필 조회 명령어
    if message.content.startswith('&/유저정보') or message.content.startswith('&/유저프로필'):
        target = message.mentions[0] if message.mentions else message.author

        data = get_user(message.guild.id, target.id)
        is_prem = check_user_premium(target) or data.get("is_premium", False)

        embed_color = 0xFFD700 if is_prem else target.color
        title_badge = "👑 [PREMIUM]" if is_prem else ""
        
        embed = discord.Embed(
            title=f"👤 {target.display_name}님의 프로필 {title_badge}",
            color=embed_color
        )
        if target.avatar:
            embed.set_thumbnail(url=target.avatar.url)
            
        embed.add_field(name="🆔 아이디", value=f"`{target.id}`", inline=True)
        embed.add_field(name="🏷️ 닉네임", value=target.name, inline=True)
        embed.add_field(name="📅 디스코드 가입일", value=f"<t:{int(target.created_at.timestamp())}:D>", inline=False)
        
        if hasattr(target, 'joined_at') and target.joined_at:
            embed.add_field(name="📥 서버 참가일", value=f"<t:{int(target.joined_at.timestamp())}:D>", inline=False)
            
        # 역할 목록 (everyone 역할 제외)
        roles = [role.mention for role in target.roles if role != message.guild.default_role]
        role_str = ", ".join(roles) if roles else "역할 없음"
        embed.add_field(name=f"🛡️ 보유 역할 ({len(roles)}개)", value=role_str, inline=False)

        if is_prem:
            embed.set_footer(text="🌟 프리미엄 적용 중: 강화 성공률 +3% | 쿨타임 50% 단축 | 출석 보너스")
        else:
            embed.set_footer(text="TOKI Bot | 프로필 조회 기능")
        
        await message.reply(embed=embed)
        return

    # 🗳️ 투표 관련 명령어 통합 처리
    if message.content.startswith('&/투표'):
        
        # 1. 만약 '&/투표종료'로 시작한다면? -> 투표 종료 로직 실행
        if message.content.startswith('&/투표종료'):
            args = message.content.split()
            if len(args) < 2:
                await message.reply("⚠️ 종료할 투표 메시지 링크를 입력해 주세요! (예: `&/투표종료 [메시지 링크]`)")
                return

            link = args[1]
            try:
                parts = link.split('/')
                channel_id = int(parts[-2])
                message_id = int(parts[-1])
                
                target_channel = message.guild.get_channel(channel_id)
                if not target_channel:
                    target_channel = await message.guild.fetch_channel(channel_id)
                    
                poll_msg = await target_channel.fetch_message(message_id)
            except Exception as e:
                await message.reply("❌ 올바른 투표 메시지 링크가 아니거나, 봇이 해당 메시지를 찾을 수 없습니다.")
                return

            yes_count = 0
            no_count = 0
            
            for reaction in poll_msg.reactions:
                if str(reaction.emoji) == "👍":
                    yes_count = reaction.count - 1 if reaction.me else reaction.count
                elif str(reaction.emoji) == "👎":
                    no_count = reaction.count - 1 if reaction.me else reaction.count

            if poll_msg.embeds:
                old_embed = poll_msg.embeds[0]
                
                result_embed = discord.Embed(
                    title="📊 투표가 종료되었습니다!",
                    description=old_embed.description,
                    color=discord.Color.orange()
                )
                result_embed.add_field(name="👍 찬성", value=f"**{yes_count}표**", inline=True)
                result_embed.add_field(name="👎 반대", value=f"**{no_count}표**", inline=True)
                
                if yes_count > no_count:
                    result_embed.add_field(name="🏆 결과", value="**찬성 가결** 🎉", inline=False)
                elif no_count > yes_count:
                    result_embed.add_field(name="🏆 결과", value="**반대 부결** ❌", inline=False)
                else:
                    result_embed.add_field(name="🏆 결과", value="**동률 (무승부)** 🤝", inline=False)
                    
                result_embed.set_footer(text=f"종료 처리자: {message.author.display_name}")

                await poll_msg.edit(embed=result_embed)
                await message.reply("✅ 투표를 성공적으로 종료하고 결과를 집계했습니다!")
            else:
                await message.reply("❌ 해당 메시지에서 투표 임베드를 찾을 수 없습니다.")
            return

        # 2. 그냥 '&/투표'라면? -> 투표 생성 로직 실행
        args = message.content.split(maxsplit=1)
        if len(args) < 2:
            await message.reply("⚠️ 투표 내용을 입력해 주세요! (예: `&/투표 내일 게임 한판 할까요?`)")
            return

        vote_content = args[1]
        
        embed = discord.Embed(
            title="🗳️ 새로운 투표가 시작되었습니다!",
            description=f"**{vote_content}**",
            color=discord.Color.green()
        )
        embed.set_footer(
            text=f"투표 주최자: {message.author.display_name}", 
            icon_url=message.author.display_avatar.url if message.author.display_avatar else None
        )

        try:
            await message.delete()
        except:
            pass

        poll_msg = await message.channel.send(embed=embed)
        await poll_msg.add_reaction("👍")
        await poll_msg.add_reaction("👎")
        return

    # 2. '&/내정보' 명령어
    if message.content == '&/내정보' or message.content == '&/돈':
        user = message.author
        data = get_user(message.guild.id, user.id)
        
        created_at = user.created_at.strftime("%Y-%m-%d %H:%M")
        joined_at = user.joined_at.strftime("%Y-%m-%d %H:%M") if user.joined_at else "정보 없음"

        await message.reply(
            f"📊 {user.mention}님의 정보\n"
            f"💰 잔액: **{data['points']:,} 크레딧**\n"
            f"📅 디스코드 가입일: `{created_at}`\n"
            f"📥 서버 가입일: `{joined_at}`"
        )

    # 📢 확성기 / 관리자 DM 전송 명령어 (&/확성기 [서버ID] [보낼메시지])
    if message.content.startswith('&/확성기') or message.content.startswith('&/공지dm'):
        # 1. 본 디스코드 서버(MAIN_GUILD_ID)의 'Admin' 역할 보유자만 사용 가능 검증
        MAIN_GUILD_ID = 1565015387467419708
        main_guild = client.get_guild(MAIN_GUILD_ID)
        is_main_admin = False
        
        if main_guild:
            main_member = main_guild.get_member(message.author.id)
            if main_member and any(role.name == "Admin" for role in main_member.roles):
                is_main_admin = True
                
        if not is_main_admin:
            await message.reply("❌ 이 명령어는 본 디스코드 서버의 `Admin` 역할을 가진 관리자만 사용할 수 있습니다!")
            return

        # 2. 인수 파싱 (서버 ID와 보낼 내용)
        args = message.content.split(maxsplit=2)
        if len(args) < 3:
            await message.reply(
                "⚠️ **사용법**: `&/확성기 [대상서버ID] [보낼 내용]`\n"
                "💡 예시: `&/확성기 123456789012345678 서버 공지사항입니다.`"
            )
            return

        target_guild_id_str = args[1]
        content_text = args[2]

        if not target_guild_id_str.isdigit():
            await message.reply("❌ 올바른 서버 ID(숫자)를 입력해 주세요.")
            return

        target_guild_id = int(target_guild_id_str)
        target_guild = client.get_guild(target_guild_id)

        if not target_guild:
            await message.reply("❌ 봇이 해당 서버에 들어가 있지 않거나 찾을 수 없습니다.")
            return

        owner = target_guild.owner
        if not owner:
            await message.reply("❌ 해당 서버의 주인을 찾을 수 없습니다.")
            return

        # 3. 서버 주인에게 DM 전송
        try:
            embed = discord.Embed(
                title="📢 [TOKI 확성기] 관리자 공지/메시지",
                description=content_text,
                color=discord.Color.gold(),
                timestamp=discord.utils.utcnow()
            )
            embed.set_author(name=f"발신 서버: {message.guild.name} (관리자: {message.author.name})")
            embed.set_footer(text="본 메시지는 TOKI 봇 확성기 시스템을 통해 전송되었습니다.")

            await owner.send(embed=embed)
            await message.reply(f"✅ **{target_guild.name}** 서버의 주인(`{owner.name}`)님에게 성공적으로 DM을 전송했습니다! 📮")
        except discord.Forbidden:
            await message.reply(f"❌ 해당 서버 주인(`{owner.name}`)님의 DM이 닫혀 있어서 메시지를 보낼 수 없습니다.")
        except Exception as e:
            await message.reply(f"❌ DM 전송 중 오류가 발생했습니다: {e}")
        return

    # 📢 전체 확성기 / 전체 서버 주인 대상 공지 DM 전송 명령어 (&/전체확성기 [보낼내용])
    if message.content.startswith('&/전체확성기') or message.content.startswith('&/전체공지'):
        # 1. 본 디스코드 서버(MAIN_GUILD_ID)의 'Admin' 역할 보유자만 사용 가능 검증
        MAIN_GUILD_ID = 1565015387467419708
        main_guild = client.get_guild(MAIN_GUILD_ID)
        is_main_admin = False
        
        if main_guild:
            main_member = main_guild.get_member(message.author.id)
            if main_member and any(role.name == "Admin" for role in main_member.roles):
                is_main_admin = True
                
        if not is_main_admin:
            await message.reply("❌ 이 명령어는 본 디스코드 서버의 `Admin` 역할을 가진 관리자만 사용할 수 있습니다!")
            return

        # 2. 내용 파싱
        args = message.content.split(maxsplit=1)
        if len(args) < 2:
            await message.reply(
                "⚠️ **사용법**: `&/전체확성기 [보낼 내용]`\n"
                "💡 예시: `&/전체확성기 모든 서버 대상 긴급 점검 및 공지 안내드립니다.`"
            )
            return

        content_text = args[1]
        
        # 안내 메시지 전송 (전송에 다소 시간이 걸릴 수 있으므로 대기 메시지 출력)
        status_msg = await message.reply("⏳ 봇이 참여 중인 모든 서버의 주인에게 확성기 메시지를 전송하고 있습니다. 잠시만 기다려 주세요...")

        success_count = 0
        fail_count = 0

        # 3. 봇이 속한 모든 서버(client.guilds) 순회
        for guild in client.guilds:
            owner = guild.owner
            if not owner:
                fail_count += 1
                continue

            try:
                embed = discord.Embed(
                    title="📢 [TOKI 전체 확성기] 긴급 공지/메시지",
                    description=content_text,
                    color=discord.Color.from_rgb(236, 72, 153),
                    timestamp=discord.utils.utcnow()
                )
                embed.set_author(name=f"발신 서버: {message.guild.name} (관리자: {message.author.name})")
                embed.add_field(name="대상 서버", value=f"{guild.name} (`{guild.id}`)", inline=False)
                embed.set_footer(text="본 메시지는 TOKI 봇 통합 확성기 시스템을 통해 전송되었습니다.")

                await owner.send(embed=embed)
                success_count += 1
                await asyncio.sleep(0.5) # 디스코드 API Rate Limit(속도 제한) 방지를 위한 짧은 딜레이
            except Exception as e:
                print(f"서버 {guild.name} 주인({owner.name})에게 DM 전송 실패: {e}")
                fail_count += 1

        # 4. 결과 요약 리포트 전송
        await status_msg.edit(
            content=f"✅ **전체 확성기 전송이 완료되었습니다!**\n"
                    f"📤 성공: **{success_count}개** 서버 주인\n"
                    f"❌ 실패/DM 닫힘: **{fail_count}개** 서버 주인"
        )
        return

    # 👑 [총관리자 추가] 특정 부서의 총관리자 추가 (중복 방지 및 교차 등록 방지)
    if message.content.startswith('&/총관리자추가'):
        if not message.guild or not isinstance(message.author, discord.Member) or not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 서버 `관리자` 권한이 필요합니다.")
            return

        args = message.content.split()
        if len(args) < 2 or not message.mentions:
            await message.reply("⚠️ 사용법: `&/총관리자추가 [부서이름] [@유저]`")
            return

        dept_name = args[1]
        target_admin = message.mentions[0]
        guild_id = str(message.guild.id)
        main_key = f"department:main_admins:{guild_id}:{dept_name}"
        sub_key = f"department:sub_admins:{guild_id}:{dept_name}"

        # 🛑 이미 총관리자로 등록되어 있는지 확인
        if r.sismember(main_key, target_admin.id):
            await message.reply(f"❌ {target_admin.mention}님은 이미 **[{dept_name}]** 부서의 **총관리자**로 등록되어 있습니다!")
            return

        # 🛑 소속 관리자에 이미 등록된 사람이면 총관리자로 중복 등록 방지
        if r.sismember(sub_key, target_admin.id):
            await message.reply(f"❌ {target_admin.mention}님은 이미 해당 부서의 **소속 관리자**로 등록되어 있습니다. (동일 부서 내 중복 등록 불가)")
            return

        r.sadd(main_key, target_admin.id)
        await message.reply(f"👑 **[{dept_name}]** 부서의 총관리자로 {target_admin.mention}님이 추가되었습니다!")
        return

    # 👥 [소속관리자 추가] 특정 부서의 소속 관리자(팀원) 추가 (중복 방지 및 교차 등록 방지)
    if message.content.startswith('&/소속관리자추가'):
        if not message.guild or not isinstance(message.author, discord.Member) or not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 서버 `관리자` 권한이 필요합니다.")
            return

        args = message.content.split()
        if len(args) < 2 or not message.mentions:
            await message.reply("⚠️ 사용법: `&/소속관리자추가 [부서이름] [@유저]`")
            return

        dept_name = args[1]
        target_sub = message.mentions[0]
        guild_id = str(message.guild.id)
        sub_key = f"department:sub_admins:{guild_id}:{dept_name}"
        main_key = f"department:main_admins:{guild_id}:{dept_name}"

        # 🛑 이미 소속 관리자로 등록되어 있는지 확인
        if r.sismember(sub_key, target_sub.id):
            await message.reply(f"❌ {target_sub.mention}님은 이미 **[{dept_name}]** 부서의 **소속 관리자**로 등록되어 있습니다!")
            return

        # 🛑 총관리자에 이미 등록된 사람이면 소속 관리자로 중복 등록 방지
        if r.sismember(main_key, target_sub.id):
            await message.reply(f"❌ {target_sub.mention}님은 이미 해당 부서의 **총관리자**로 등록되어 있습니다. (동일 부서 내 중복 등록 불가)")
            return

        r.sadd(sub_key, target_sub.id)
        await message.reply(f"✅ **[{dept_name}]** 부서의 소속 관리자로 {target_sub.mention}님이 추가되었습니다!")
        return

    # 📋 [부서 현황 조회] 특정 부서의 총관리자 및 소속 관리자 목록 확인
    # 사용법: &/부서현황 [부서이름]
    if message.content.startswith('&/부서현황'):
        if not message.guild:
            return

        args = message.content.split()
        if len(args) < 2:
            await message.reply("⚠️ 조회할 부서 이름을 입력해 주세요! (예: `&/부서현황 개발팀`)")
            return

        dept_name = args[1]
        guild_id = str(message.guild.id)
        
        main_ids = r.smembers(f"department:main_admins:{guild_id}:{dept_name}")
        sub_ids = r.smembers(f"department:sub_admins:{guild_id}:{dept_name}")

        if not main_ids and not sub_ids:
            await message.reply(f"📌 서버 내 등록된 **[{dept_name}]** 부서 정보를 찾을 수 없습니다.")
            return

        # 총관리자 리스트 정리
        main_list = []
        for m_id in main_ids:
            m_id_str = m_id.decode('utf-8') if isinstance(m_id, bytes) else str(m_id)
            m_member = message.guild.get_member(int(m_id_str))
            main_list.append(m_member.mention if m_member else f"`{m_id_str}`")
        main_str = ", ".join(main_list) if main_list else "등록된 총관리자 없음"

        # 소속관리자 리스트 정리
        sub_list = []
        for s_id in sub_ids:
            s_id_str = s_id.decode('utf-8') if isinstance(s_id, bytes) else str(s_id)
            s_member = message.guild.get_member(int(s_id_str))
            sub_list.append(s_member.mention if s_member else f"`{s_id_str}`")
        sub_str = ", ".join(sub_list) if sub_list else "등록된 소속 관리자 없음"

        embed = discord.Embed(title=f"🏢 [{dept_name}] 부서 관리 체계 현황", color=discord.Color.gold(), timestamp=discord.utils.utcnow())
        embed.add_field(name="👑 총관리자 목록 (복수)", value=main_str, inline=False)
        embed.add_field(name="👥 소속 관리자(팀원) 목록", value=sub_str, inline=False)
        
        await message.reply(embed=embed)
        return

    # ❌ [총관리자 제거]
    if message.content.startswith('&/총관리자제거'):
        if not message.guild or not isinstance(message.author, discord.Member) or not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 서버 `관리자` 권한이 필요합니다.")
            return

        args = message.content.split()
        if len(args) < 2 or not message.mentions:
            await message.reply("⚠️ 사용법: `&/총관리자제거 [부서이름] [@유저]`")
            return

        dept_name = args[1]
        target_admin = message.mentions[0]
        guild_id = str(message.guild.id)
        
        removed = r.srem(f"department:main_admins:{guild_id}:{dept_name}", target_admin.id)
        if removed > 0:
            await message.reply(f"✅ **[{dept_name}]** 부서의 총관리자 목록에서 {target_admin.mention}님이 제외되었습니다.")
        else:
            await message.reply(f"📌 {target_admin.mention}님은 해당 부서의 총관리자가 아닙니다.")
        return

    # ❌ [소속관리자 제거]
    if message.content.startswith('&/소속관리자제거'):
        if not message.guild or not isinstance(message.author, discord.Member) or not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 서버 `관리자` 권한이 필요합니다.")
            return

        args = message.content.split()
        if len(args) < 2 or not message.mentions:
            await message.reply("⚠️ 사용법: `&/소속관리자제거 [부서이름] [@유저]`")
            return

        dept_name = args[1]
        target_sub = message.mentions[0]
        guild_id = str(message.guild.id)
        
        removed = r.srem(f"department:sub_admins:{guild_id}:{dept_name}", target_sub.id)
        if removed > 0:
            await message.reply(f"✅ **[{dept_name}]** 부서의 소속 관리자 목록에서 {target_sub.mention}님이 제외되었습니다.")
        else:
            await message.reply(f"📌 {target_sub.mention}님은 해당 부서의 소속 관리자가 아닙니다.")
        return

    # 📈 개인 실적 확인 명령어 (&/실적확인)
    if message.content == '&/실적확인' or message.content == '&/내실적':
        user = message.author
        user_id = str(user.id)
        guild_id = str(message.guild.id)
        data = get_user(guild_id, user_id)

        is_user_prem = check_user_premium(user) or data.get("is_premium", False)
        is_owner_prem = check_server_owner_premium(message.guild)

        if not is_user_prem and not is_owner_prem:
            await message.reply("🔒 **[PREMIUM 전용]** 이 서버는 **서버 주인**이 프리미엄을 보유하고 있지 않아 실적 확인 기능을 사용할 수 없습니다!")
        
        from datetime import datetime, timedelta
        
        # 1. 유저가 어떤 부서의 '소속 관리자'인지 확인 (총관리자가 아니라 소속 관리자인지 체크)
        is_sub_admin_only = False
        sub_keys = r.keys(f"department:sub_admins:{guild_id}:*")
        for sub_key in sub_keys:
            if r.sismember(sub_key, user.id):
                # 총관리자도 겸하고 있는지 확인 (총관리자 겸직이 아닐 때만 당일 제한 적용)
                dept_name = sub_key.decode('utf-8').split(":")[-1] if isinstance(sub_key, bytes) else sub_key.split(":")[-1]
                main_key = f"department:main_admins:{guild_id}:{dept_name}"
                if not r.sismember(main_key, user.id):
                    is_sub_admin_only = True
                    break

        today_str = datetime.now().strftime("%Y-%m-%d")
        
        if is_sub_admin_only:
            # 📌 소속 관리자인 경우: '당일 실적'만 조회
            c_key = f"activity:chat:{guild_id}:{user_id}:{today_str}"
            v_key = f"activity:voice:{guild_id}:{user_id}:{today_str}"
            
            total_chat = int(r.get(c_key) or 0)
            total_voice_seconds = int(r.get(v_key) or 0)
            period_title = f"📊 [{user.display_name}]님의 오늘 하루 활동 실적 (소속 관리자 전용)"
            period_desc = "현재 서버에서 집계된 회원님의 **당일** 활동량입니다."
        else:
            # 👑 총관리자 또는 일반 유저인 경우: 기존처럼 '최근 7일 실적' 조회
            total_chat = 0
            total_voice_seconds = 0
            
            for i in range(7):
                check_date = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
                c_key = f"activity:chat:{guild_id}:{user_id}:{check_date}"
                v_key = f"activity:voice:{guild_id}:{user_id}:{check_date}"
                
                total_chat += int(r.get(c_key) or 0)
                total_voice_seconds += int(r.get(v_key) or 0)
                
            period_title = f"📊 [{user.display_name}]님의 최근 7일 활동 실적"
            period_desc = "현재 서버에서 집계된 회원님의 주간 활동량입니다."

        chat_score = total_chat * 150  # 채팅 횟수와 점수를 동일하게 매칭 (원하시는 배율이 있다면 여기서 곱해주시면 됩니다)
        
        v_m, v_s = divmod(total_voice_seconds, 60)
        v_h, v_m = divmod(v_m, 60)
        voice_str = f"{v_h}시간 {v_m}분 {v_s}초"
        
        embed = discord.Embed(
            title=period_title,
            description=period_desc,
            color=discord.Color.from_rgb(99, 102, 241),
            timestamp=discord.utils.utcnow()
        )
        embed.add_field(name="💬 총 텍스트 채팅", value=f"`{total_chat:,}회` (점수: **{chat_score:,}점**)", inline=True)
        embed.add_field(name="🔊 총 음성 채널 접속", value=f"`{voice_str}`", inline=True)
        embed.set_footer(text="TOKI Bot 실적 확인 시스템")
        
        try:
            await user.send(embed=embed)
            await message.reply(f"📮 {user.mention}님, 실적 내역을 **개인 DM**으로 전송해 드렸습니다!")
        except discord.Forbidden:
            await message.reply(f"❌ {user.mention}님의 DM이 닫혀 있어 실적 전송에 실패했습니다. DM을 열어주세요!")
        return
    
    # 🏢 출근 명령어 (&/출근)
    if message.content == '&/출근':
        user = message.author
        user_id = str(user.id)
        data = get_user(message.guild.id, user.id)
        
        # 👑 개인 프리미엄 OR 현재 서버의 '주인'이 프리미엄인지 확인
        is_user_prem = check_user_premium(user) or data.get("is_premium", False)
        is_owner_prem = check_server_owner_premium(message.guild)
        
        if not is_user_prem and not is_owner_prem:
            await message.reply("🔒 **[PREMIUM 전용]** 이 서버는 **서버 주인**이 프리미엄을 보유하고 있지 않아 출퇴근 기능을 사용할 수 없습니다! ✨")
            return
            
        work_start_key = f"work_start:{user_id}"
        if r.get(work_start_key):
            await message.reply(f"⏳ {user.mention}님, 이미 출근 상태입니다! 퇴근할 때 `&/퇴근`을 입력해 주세요.")
            return
            
        current_timestamp = time.time()
        r.set(work_start_key, current_timestamp)
        
        from datetime import datetime
        now = datetime.now()
        centi = now.microsecond // 10000  # 마이크로초를 2자리 숫자(00~99)로 변환
        start_time_str = now.strftime("%Y년 %m월 %d일 %H시 %M분 %S초") + f" {centi:02d}"
        
        await message.reply(
            f"🏢 **[{user.display_name}]님의 출근이 기록되었습니다!** ☀️\n"
            f"🕒 출근 시각: `{start_time_str}`\n"
            f"💡 업무나 공부가 끝난 후 `&/퇴근`을 입력해 시간을 정산하세요!"
        )
        return

    # 🏢 퇴근 명령어 (&/퇴근)
    if message.content == '&/퇴근':
        user = message.author
        user_id = str(user.id)
        data = get_user(message.guild.id, user.id)
        
        is_user_prem = check_user_premium(user) or data.get("is_premium", False)
        is_owner_prem = check_server_owner_premium(message.guild)
        
        if not is_user_prem and not is_owner_prem:
            await message.reply("🔒 **[PREMIUM 전용]** 이 서버는 **서버 주인**이 프리미엄을 보유하고 있지 않아 출퇴근 기능을 사용할 수 없습니다! ✨")
            return
            
        work_start_key = f"work_start:{user_id}"
        start_time_raw = r.get(work_start_key)
        
        if not start_time_raw:
            await message.reply(f"❌ {user.mention}님은 아직 출근 상태가 아닙니다! 먼저 `&/출근`을 입력해 주세요.")
            return
            
        start_time = float(start_time_raw)
        r.delete(work_start_key)
        
        current_timestamp = time.time()
        elapsed_seconds = int(current_timestamp - start_time)
        
        from datetime import datetime
        now = datetime.now()
        centi = now.microsecond // 10000
        end_time_str = now.strftime("%Y년 %m월 %d일 %H시 %M분 %S초") + f" {centi:02d}"
        
        m, s = divmod(elapsed_seconds, 60)
        h, m = divmod(m, 60)
        
        if h > 0:
            duration_str = f"{h}시간 {m}분 {s}초"
        elif m > 0:
            duration_str = f"{m}분 {s}초"
        else:
            duration_str = f"{s}초"
            
        await message.reply(
            f"🏡 **[{user.display_name}]님의 퇴근이 완료되었습니다! 수고하셨습니다!** 🌙\n"
            f"🕒 퇴근 시각: `{end_time_str}`\n"
            f"⏱️ 오늘 총 집중(근무) 시간: **`{duration_str}`**"
        )
        return

    # 💳 [내 서버 전용] 포스타입 결제 인증 패널 생성 (&/포스타입티켓패널 또는 &/포스타입패널)
    if message.content == '&/포스타입티켓패널' or message.content == '&/포스타입패널':
        if not message.author.guild_permissions.manage_channels and not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `채널 관리` 권한이 필요합니다.")
            return

        embed = discord.Embed(
            title="💳 포스타입 멤버십 후원 인증 센터",
            description="포스타입에서 멤버십 후원을 완료하신 분들은 아래 **[💳 포스타입 멤버십 인증하기]** 버튼을 눌러주세요!\n\n"
                        "버튼을 누르시면 관리자와의 1:1 비밀 채널이 생성되어 안전하게 영수증을 인증하실 수 있습니다.",
            color=discord.Color.gold()
        )
        embed.set_footer(text="TOKI Bot 후원 인증 시스템")

        await message.channel.send(embed=embed, view=PostypeTicketView())
        try:
            await message.delete()
        except:
            pass
        return

    # 🎫 [범용 서버용] 1:1 일반 문의 패널 생성 (&/티켓패널 또는 &/문의패널)
    if message.content == '&/티켓패널' or message.content == '&/문의패널':
        if not message.author.guild_permissions.manage_channels and not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `채널 관리` 권한이 필요합니다.")
            return

        embed = discord.Embed(
            title="🎫 고객센터 & 1:1 문의 채널",
            description="서버 이용 중 문의 사항이나 신고할 내용이 있으신가요?\n\n"
                        "아래 **[🎫 1:1 문의 티켓 열기]** 버튼을 누르시면 **나와 관리자만 입장할 수 있는 비밀 채널**이 곧바로 생성됩니다!",
            color=discord.Color.from_rgb(99, 102, 241)
        )
        embed.set_footer(text="TOKI Bot 티켓 시스템")

        await message.channel.send(embed=embed, view=GeneralTicketView())
        try:
            await message.delete()
        except:
            pass
        return

    # 3. '&/주사위' 명령어
    if message.content.startswith('&/주사위'):
        if not bot_config.get("dice", True):
            await message.reply("❌️ 이 명령어는 현재 해당 서버 관리자에 의해 **비활성화**되어 있습니다.")
            return

        args = message.content.split()
        min_val, max_val = 1, 6

        if len(args) == 2 and args[1].isdigit():
            max_val = int(args[1])
        elif len(args) >= 3 and args[1].isdigit() and args[2].isdigit():
            min_val, max_val = int(args[1]), int(args[2])

        if min_val >= max_val:
            await message.reply("⚠️ 최대값은 최소값보다 커야 합니다!")
            return

        result = random.randint(min_val, max_val)
        await message.reply(f"🎲 {message.author.mention}님이 **{min_val:,} ~ {max_val:,}** 사이의 주사위를 굴렸습니다!\n결과: **[{result:,}]** ✨")

    # ⏱️ 1. 타이머 시작 명령어 (&/타이머시작)
    if message.content == '&/타이머시작':
        user_id = str(message.author.id)
        
        # Redis 또는 전역 딕셔너리로 진행 중인 타이머 체크
        active_timers_key = f"timer_start:{user_id}"
        if r.get(active_timers_key):
            await message.reply(f"⏳ {message.author.mention}님, 이미 타이머가 진행 중입니다!")
            return
            
        # 현재 시작 시간 저장
        r.set(active_timers_key, time.time())
        
        await message.reply(f"⏱️ | 타이머를 시작했습니다!")
        return

    # ⏱️ 2. 타이머 종료 및 기록 확인 명령어 (&/타이머종료)
    if message.content == '&/타이머종료':
        user_id = str(message.author.id)
        active_timers_key = f"timer_start:{user_id}"
        
        start_time_raw = r.get(active_timers_key)
        if not start_time_raw:
            await message.reply(f"❌ {message.author.mention}님, 먼저 `&/타이머시작` 명령어로 타이머를 켜주세요!")
            return
            
        # 시작 시간 가져오기 및 진행 중인 타이머 삭제
        start_time = float(start_time_raw)
        r.delete(active_timers_key)
        
        # 이번 세션 소요 시간 (초)
        elapsed_time = int(time.time() - start_time)
        
        # Redis에서 기존 누적 시간 가져오기 (없으면 0초)
        total_time_key = f"timer_total:{user_id}"
        current_total = int(r.get(total_time_key) or 0)
        
        # 새로운 총 누적 시간 계산 및 저장
        new_total = current_total + elapsed_time
        r.set(total_time_key, new_total)
        
        # 시:분:초 포맷팅 함수 (HH:MM:SS 형태로 변환)
        def format_duration(seconds):
            m, s = divmod(seconds, 60)
            h, m = divmod(m, 60)
            return f"{h:02d}:{m:02d}:{s:02d}"
            
        session_str = format_duration(elapsed_time)
        total_str = format_duration(new_total)
            
        await message.reply(
            f"⏱️ | 타이머를 종료했습니다!\n"
            f"이번 세션: `{session_str}`\n"
            f"총 누적 시간: `{total_str}`"
        )
        return

    # ⏱️ 3. 타이머 누적 시간 초기화 명령어 (&/타이머초기화)
    if message.content == '&/타이머초기화' or message.content == '&/타이머리셋':
        user_id = str(message.author.id)
        total_time_key = f"timer_total:{user_id}"
        
        # Redis에 저장된 누적 시간 데이터 삭제
        if r.exists(total_time_key):
            r.delete(total_time_key)
            await message.reply(f"🔄 {message.author.mention}님의 타이머 누적 시간이 성공적으로 초기화되었습니다!")
        else:
            await message.reply(f"📌 {message.author.mention}님, 초기화할 누적 시간 데이터가 없습니다.")
        return

    # 4. '&/골라' 명령어
    if message.content.startswith('&/골라'):
        if not bot_config.get("pick", True):
            await message.reply("❌️ 이 명령어는 현재 해당 서버 관리자에 의해 **비활성화**되어 있습니다.")
            return

        options = message.content.split()[1:]
        if len(options) < 2:
            await message.reply("⚠️ 선택지를 2개 이상 입력해 주세요!")
            return

        chosen = random.choice(options)
        await message.reply(f"🤔 제 추천은.. **[{chosen}]** 입니다! 🐰")

    # 5. '&/강화' 명령어
    if message.content.startswith('&/강화'):
        if not bot_config.get("enhance", True):
            await message.reply("❌️ 이 명령어는 현재 해당 서버 관리자에 의해 **비활성화**되어 있습니다.")
            return

        user_id = message.author.id
        current_time = time.time()
        
        # 1. 유저 데이터를 가장 먼저 불러옵니다.
        data = get_user(message.guild.id, user_id)

        # 2. 띄어쓰기가 포함된 장비 이름을 인식하고, 안 적었으면 현재 장착 중인 장비를 가져옵니다.
        args = message.content.split()
        target_item = " ".join(args[1:]) if len(args) > 1 else data.get("equipped", "기본 장비")

        if len(target_item) > 15:
            await message.reply("⚠️ 장비 이름은 15글자 이내로 설정해 주세요!")
            return

        # 3. 프리미엄 여부 및 쿨타임 검사
        user_is_premium = check_user_premium(message.author) or data.get("is_premium", False)
        cooldown_time = 30 if user_is_premium else 60

        if user_id in cooldowns:
            elapsed_time = current_time - cooldowns[user_id]
            if elapsed_time < cooldown_time:
                left_time = int(cooldown_time - elapsed_time)
                minutes = left_time // 60
                seconds = left_time % 60
                time_str = f"{seconds}초" if minutes == 0 else f"{minutes}분 {seconds}초"

                prem_notice = " (👑 프리미엄 혜택 적용으로 쿨타임이 50% 단축되었습니다!)" if user_is_premium else ""
                await message.reply(f"⏳ **강화 쿨타임 중입니다!** 약 **{time_str}** 뒤에 다시 시도해 주세요. ⏱️{prem_notice}")
                return

        cooldowns[user_id] = current_time

        # 4. 인벤토리에 해당 장비가 없으면 새로 생성 (+0레벨)
        if "items" not in data:
            data["items"] = {}
            
        if target_item not in data["items"]:
            data["items"][target_item] = {"level": 0}
            await message.channel.send(f"✨ 새로운 장비 **[{target_item}]**을(를) 획득하여 인벤토리에 등록했습니다! (시작 레벨: `+0`)")

        # 5. 현재 장착 장비 갱신 및 레벨 가져오기
        data["equipped"] = target_item
        current_level = data["items"][target_item]["level"]

        cost = 200
        if data['points'] < cost:
            await message.reply(f"❌ 강화 비용이 부족합니다! (필요 비용: **{cost} 크레딧** / 현재 잔액: **{data['points']:,} 크레딧**)")
            return

        free_chance = random.randint(1, 100)
        is_free = free_chance <= 5

        if not is_free:
            data['points'] -= cost

        # 성공률 계산 시 해당 장비의 현재 레벨(current_level) 사용
        base_rate = max(20.0, 60.0 - (current_level * 3.75))
        random_offset = random.uniform(-10.0, 10.0)
        success_rate = round(max(5.0, min(95.0, base_rate + random_offset)), 2)

        if user_is_premium:
            success_rate += 3.0

        chance = random.uniform(0.01, 100.00)
        free_text = "🎁 **[LUCKY! 무료 강화 찬스 발동!]** 이번 강화는 비용이 소모되지 않았습니다!\n" if is_free else ""

        if chance <= success_rate:
            if random.randint(1, 100) <= 25:
                level_up = random.randint(9, 15)
                data["items"][target_item]["level"] += level_up
                new_lv = data["items"][target_item]["level"]
                data['points'] += 900
                await message.reply(
                    f"{free_text}"
                    f"🌟 **[`{success_rate}%` 확률로 강화 대성공!]**\n"
                    f"[{target_item}] 레벨 `+{level_up}` 폭등! (현재 레벨: `+{new_lv}`) 🚀\n"
                    f"🎁 보상 **+900 크레딧** 획득!"
                )
            else:
                level_up = random.randint(1, 8)
                data["items"][target_item]["level"] += level_up
                new_lv = data["items"][target_item]["level"]
                data['points'] += 300
                await message.reply(
                    f"{free_text}"
                    f"✨ **[`{success_rate}%` 확률로 강화 성공!]**\n"
                    f"[{target_item}] 레벨 `+{level_up}` 상승! (현재 레벨: `+{new_lv}`) 🎉\n"
                    f"🎁 보상 **+300 크레딧** 획득!"
                )
        else:
            fail_chance = random.randint(1, 100)
            new_lv = data["items"][target_item]["level"]
        
            if fail_chance <= 50:
                await message.reply(
                    f"{free_text}\n"
                    f"🛡️ **[`{success_rate}%` 확률로 강화 실패.. (유지)]** [{target_item}] (현재 레벨: `+{new_lv}`)"
                )
            elif fail_chance <= 80:
                level_down = random.randint(1, 7)
                data["items"][target_item]["level"] = max(0, new_lv - level_down)
                new_lv = data["items"][target_item]["level"]
                await message.reply(
                    f"{free_text}\n"
                    f"📉 **[`{success_rate}%` 확률로 강화 실패... (하락)]** [{target_item}] 레벨 `-{level_down}` 하락! (현재 레벨: `+{new_lv}`)"
                )
            else:
                level_down = random.randint(8, 15)
                data["items"][target_item]["level"] = max(0, new_lv - level_down)
                new_lv = data["items"][target_item]["level"]
                await message.reply(
                    f"{free_text}\n"
                    f"💥 **[`{success_rate}%` 확률로 강화 실패.... (대폭 하락!)]** [{target_item}] 레벨 `-{level_down}` 하락! (현재 레벨: `+{new_lv}`)"
                )

        save_data()
        return

    # 🎒 보유 장비 및 인벤토리 조회 명령어 (&/내장비)
    if message.content == '&/내장비' or message.content == '&/인벤토리' or message.content == '&/장비목록':
        user = message.author
        data = get_user(message.guild.id, user.id)
        
        items = data.get("items", {})
        equipped = data.get("equipped", "기본 장비")

        avatar_url = user.avatar.url if user.avatar else user.default_avatar.url
        embed = discord.Embed(
            title=f"🎒 {user.display_name}님의 장비 인벤토리",
            color=discord.Color.from_rgb(99, 102, 241)
        )
        embed.set_thumbnail(url=avatar_url)

        if not items:
            embed.description = "보유 중인 장비가 없습니다. `&/강화 [장비이름]`으로 장비를 만들어보세요!"
        else:
            eq_level = items.get(equipped, {}).get('level', 0)
            desc = f"⚔️ **현재 장착 중인 주력 장비**: `[{equipped}]` (레벨: `+{eq_level}`)\n\n📋 **보유 중인 전체 장비 목록**:\n"
            for item_name, info in items.items():
                lv = info.get("level", 0)
                is_eq = " ⭐ (장착 중)" if item_name == equipped else ""
                desc += f"• **[{item_name}]** : 레벨 `+{lv}`{is_eq}\n"
            embed.description = desc

        embed.set_footer(text="💡 장비를 바꾸거나 강화하려면 `&/강화 [장비이름]`을 입력하세요!")
        await message.reply(embed=embed)
        return

    # 🗑️ [장비 삭제 명령어] (&/장비삭제 [장비이름])
    if message.content.startswith('&/장비삭제') or message.content.startswith('&/장비처분'):
        args = message.content.split()
        if len(args) < 2:
            await message.reply("⚠️ 삭제할 장비 이름을 입력해 주세요! (예: `&/장비삭제 [장비이름]`)")
            return

        target_item = " ".join(args[1:])
        user_id = str(message.author.id)
        data = get_user(message.guild.id, user_id)

        items = data.get("items", {})
        if target_item not in items:
            await message.reply(f"❌ 인벤토리에 **[{target_item}]** 장비가 없습니다! `&/내장비`로 보유 중인 장비를 확인해 주세요.")
            return

        # 기본 장비는 삭제 방지
        if target_item == "기본 장비":
            await message.reply("❌ 기본 장비는 삭제할 수 없습니다!")
            return

        # 인벤토리에서 장비 삭제
        del data["items"][target_item]

        # 만약 현재 장착 중이던 장비였다면 '기본 장비'로 자동 전환
        if data.get("equipped") == target_item:
            data["equipped"] = "기본 장비"
            if "기본 장비" not in data["items"]:
                data["items"]["기본 장비"] = {"level": 0}

        save_data()

        await message.reply(f"🗑️ 인벤토리에서 **[{target_item}]** 장비를 성공적으로 삭제(처분)했습니다!")
        return

    # 📅 출석 체크 명령어 (&/출석 또는 &/출석체크)
    if message.content == '&/출석' or message.content == '&/출석체크'or message.content == '&/출첵':
        from datetime import datetime
        
        user_id = str(message.author.id)
        data = get_user(message.guild.id, user_id)
        
        # 오늘 날짜 가져오기 (예: "2026-10-28")
        today_str = datetime.now().strftime("%Y-%m-%d")
        
        # 이미 오늘 출석했는지 확인
        if data.get("last_checkin") == today_str:
            await message.reply(f"⏳ {message.author.mention}님, 오늘은 이미 출석체크를 완료하셨습니다! 내일 다시 시도해 주세요. 🌙")
            return
            
        # 프리미엄 여부에 따른 보상 차등 지급 (일반 1만, 프리미엄 1.5만)
        is_prem = check_user_premium(message.author) or data.get("is_premium", False)
        reward = 15000 if is_prem else 10000
        
        # 데이터 반영 (포인트 지급 및 오늘 날짜 기록)
        data['points'] += reward
        data['last_checkin'] = today_str
        save_data()
        
        prem_badge = "👑 [프리미엄 보상]" if is_prem else "🎁 [일반 보상]"
        
        await message.reply(
            f"📅 **{message.author.display_name}님의 오늘의 출석 완료!**\n"
            f"{prem_badge} 출석 보상으로 **`{reward:,} 크레딧`**을 획득하셨습니다! ✨\n"
            f"💰 현재 잔액: **{data['points']:,} 크레딧**"
        )
        return

    # 🎁 프리미엄 전용 보급 상자 (&/보급상자 또는 &/상자)
    if message.content == '&/보급상자' or message.content == '&/상자':
        from datetime import datetime
        
        user_id = str(message.author.id)
        data = get_user(message.guild.id, user_id)
        
        # 👑 1. 프리미엄 유저 전용 체크
        user_is_premium = check_user_premium(message.author) or data.get("is_premium", False)
        if not user_is_premium:
            await message.reply("🔒 **[PREMIUM 전용]** 보급 상자는 프리미엄 유저 전용 혜택입니다! ✨")
            return
            
        today_str = datetime.now().strftime("%Y-%m-%d")
        
        # ⏳ 2. 하루 1회 수령 제한 체크
        if data.get("last_box") == today_str:
            await message.reply(f"⏳ {message.author.mention}님, 오늘의 보급 상자는 이미 개봉하셨습니다! 내일 다시 열어주세요. 🌙")
            return
            
        # 🎲 3. 수정된 보급 상자 확률 테이블 (전설 확률 0.5%로 대폭 감소!)
        # 일반 60%, 희귀 28%, 영웅 11.5%, 전설(100만~150만) 0.5%
        rand_val = random.uniform(0, 100)
        
        if rand_val < 60.0:
            reward = random.randint(5000, 10000)
            grade = "⚪ [일반 보급 상자]"
            msg = "소소한 지원금이 나왔습니다!"
        elif rand_val < 88.0:
            reward = random.randint(15000, 25000)
            grade = "🔵 [희귀 보급 상자]"
            msg = "쏠쏠한 크레딧 보따리가 나왔습니다!"
        elif rand_val < 99.5:
            reward = random.randint(40000, 60000)
            grade = "🟣 [영웅 보급 상자]"
            msg = "대박! 상당한 액수의 보급품이 도착했습니다!"
        else:
            # 🟡 전설 잭팟: 100만 ~ 150만 크레딧 (확률 0.5%)
            reward = random.randint(1000000, 1500000)
            grade = "🟡 [👑 극희귀 전설의 잭팟 상자]"
            msg = "🚨 **[역대급 대박]** 미쳤다!! 서버를 뒤흔든 100만 크레딧 잭팟이 터졌습니다!!"

        # 데이터 반영
        data['points'] += reward
        data['last_box'] = today_str
        save_data()
        
        await message.reply(
            f"🎁 **{message.author.display_name}님이 {grade}를 개봉하셨습니다!**\n"
            f"💬 {msg}\n"
            f"💰 획득 보상: **`+{reward:,} 크레딧`**\n"
            f"💼 현재 잔액: **{data['points']:,} 크레딧**"
        )
        return

    # 👑 프리미엄 설정 명령어 (봇 개발자/나 전용)
    if message.content.startswith('&/프리미엄설정'):

        MY_DISCORD_ID = os.environ.get("DEVELOPER_ID", "833473620466204672")
        
        if str(message.author.id) != MY_DISCORD_ID:
            await message.reply("❌ 이 명령어는 봇 개발자만 사용할 수 있습니다!")
            return

        if not message.mentions:
            await message.reply("⚠️ 프리미엄을 적용할 유저를 멘션해 주세요! (예: `&/프리미엄설정 @유저`)")
            return

        target_member = message.mentions[0]

        guild = message.guild
        premium_role = discord.utils.get(guild.roles, name="PREMIUM-user")

        if not premium_role:
            await message.reply("❌️ 서버에 `PREMIUM-user` 역할이 없습니다. 역할 이름을 정확히 생성해 주세요.")
            return
        
        data = get_user(message.guild.id, target_member.id)
        
        has_role = premium_role in target_member.roles

        try:
            if has_role:
                await target_member.remove_roles(premium_role, reason="프리미엄 해제 명령어 사용")
                data["is_premium"] = False
                status_str = "해제 ❌️"
            else:
                await target_member.add_roles(premium_role, reason="프리미엄 활성화 명령어 사용")
                data["is_premium"] = True
                status_str = "활성화 👑"

            save_data()
        except discord.Forbidden:
            await message.reply("❌️ 봇의 권한이 부족하여 역할을 변경할 수 없습니다. (봇의 역할 위치를 유저 역할보다 위로 올려주세요)")
            return

        status_str = "활성화 👑" if data["is_premium"] else "해제 ❌"
        await message.reply(f"✨ **{target_member.display_name}**님의 프리미엄 혜택이 **{status_str}** 되었습니다!")
        return

    # 🎂 생일 등록 명령어 (&/생일등록 MM-DD)
    if message.content.startswith('&/생일등록'):
        args = message.content.split()
        if len(args) < 2:
            await message.reply("⚠️ 생일을 올바른 형식으로 입력해 주세요! 예: `&/생일등록 08-15` 또는 `&/생일등록 12-25`")
            return
            
        bday_str = args[1].strip()
        try:
            # 월-일 형식 검증
            datetime.strptime(bday_str, "%m-%d")
        except ValueError:
            await message.reply("⚠️ 날짜 형식이 올바르지 않습니다. `MM-DD` 형식(예: `05-05`)으로 입력해 주세요.")
            return

        guild_id = str(message.guild.id)
        user_id = str(message.author.id)
        
        u_data = get_user(guild_id, user_id)
        u_data["birthday"] = bday_str
        save_data()

        await message.reply(f"🎂 {message.author.mention}님의 생일이 **`{bday_str}`** 로 성공적으로 등록되었습니다!")
        return

    # 🎂 서버 생일 목록 조회 (&/생일목록)
    if message.content == '&/생일목록':
        guild_id = str(message.guild.id)
        if guild_id not in user_data or not user_data[guild_id]:
            await message.reply("📌 아직 서버에 등록된 생일 데이터가 없습니다.")
            return

        bday_list = []
        for uid, u_info in user_data[guild_id].items():
            if "birthday" in u_info:
                member = message.guild.get_member(int(uid))
                name = member.display_name if member else f"유저({uid})"
                bday_list.append((u_info["birthday"], name))

        if not bday_list:
            await message.reply("📌 아직 생일을 등록한 유저가 없습니다. `&/생일등록 MM-DD`로 등록해 보세요!")
            return

        # 월-일 순서로 정렬
        bday_list.sort(key=lambda x: x[0])

        embed = discord.Embed(
            title=f"🎉 {message.guild.name} 서버 멤버 생일 명단",
            color=discord.Color.pink()
        )
        desc = ""
        for bday, name in bday_list:
            desc += f"🎂 **{bday}** — {name}\n"
        
        embed.description = desc
        embed.set_footer(text="TOKI Bot 생일 알림 시스템")
        await message.reply(embed=embed)
        return
    
    # ➕ 할 일 추가 (&/할일추가 [내용])
    if message.content.startswith('&/할일추가'):
        task_text = message.content[len('&/할일추가'):].strip()
        if not task_text:
            await message.reply("⚠️ 추가할 할 일 내용을 입력해 주세요! 예: `&/할일추가 파이썬 공부하기`")
            return

        guild_id = str(message.guild.id)
        user_id = str(message.author.id)
        u_data = get_user(guild_id, user_id)

        if "todos" not in u_data:
            u_data["todos"] = []

        u_data["todos"].append(task_text)
        save_data()

        task_idx = len(u_data["todos"])
        await message.reply(f"📝 **할 일이 추가되었습니다!**\n`[{task_idx}]` {task_text}")
        return

    # 📋 할 일 목록 조회 (&/할일목록)
    if message.content == '&/할일목록' or message.content == '&/할일':
        guild_id = str(message.guild.id)
        user_id = str(message.author.id)
        u_data = get_user(guild_id, user_id)

        todos = u_data.get("todos", [])
        if not todos:
            await message.reply("📌 현재 등록된 할 일이 없습니다! `&/할일추가 [내용]`으로 목록을 작성해 보세요.")
            return

        embed = discord.Embed(
            title=f"📋 {message.author.display_name}님의 할 일 목록",
            color=discord.Color.teal()
        )
        
        desc = ""
        for idx, task in enumerate(todos, start=1):
            desc += f"**{idx}.** {task}\n"

        embed.description = desc
        embed.set_footer(text="삭제하려면 '&/할일완료 [번호]'를 입력하세요.")
        await message.reply(embed=embed)
        return

    # ✅ 할 일 완료/삭제 (&/할일완료 [번호])
    if message.content.startswith('&/할일완료'):
        args = message.content.split()
        if len(args) < 2 or not args[1].isdigit():
            await message.reply("⚠️ 완료할 할 일의 번호를 입력해 주세요! 예: `&/할일완료 1`")
            return

        idx = int(args[1]) - 1
        guild_id = str(message.guild.id)
        user_id = str(message.author.id)
        u_data = get_user(guild_id, user_id)

        todos = u_data.get("todos", [])
        if idx < 0 or idx >= len(todos):
            await message.reply("⚠️ 해당 번호의 할 일을 찾을 수 없습니다. `&/할일목록`으로 번호를 확인해 주세요.")
            return

        completed_task = todos.pop(idx)
        save_data()

        await message.reply(f"🎉 **할 일 완료!** `[{completed_task}]` 항목을 목록에서 제거했습니다.")
        return

    # ⚔️ 1대1 초성 퀴즈 대결 신청 명령어
    if message.content.startswith('&/초성퀴즈') or message.content.startswith('&/퀴즈'):
        if not message.mentions:
            await message.reply("⚠️ 대결할 상대방을 멘션해 주세요! 예: `&/초성퀴즈 @태그`")
            return
            
        target_user = message.mentions[0]
        if target_user.bot or target_user.id == message.author.id:
            await message.reply("⚠️ 자기 자신이나 봇과는 1대1 대결을 할 수 없습니다.")
            return

        channel_id = message.channel.id
        if channel_id in active_quizzes and active_quizzes[channel_id]["is_running"]:
            await message.reply("⚠️ 이미 이 채널에서 진행 중인 퀴즈가 있습니다!")
            return

        # 랜덤 문제 추출
        quiz = random.choice(QUIZ_WORDS)
        active_quizzes[channel_id] = {
            "answer": quiz["word"],
            "chosung": quiz["chosung"],
            "p1": message.author.id,       # 신청자 ID
            "p2": target_user.id,          # 대결 상대 ID
            "is_running": True
        }

        embed = discord.Embed(
            title="⚔️ [1대1 초성 퀴즈 대결!]",
            description=(
                f"**{message.author.mention}** VS **{target_user.mention}**\n\n"
                f"두 분 중 **먼저 정답을 맞히는 사람**이 승리합니다!\n\n"
                f"# 🧩 초성: `{quiz['chosung']}`"
            ),
            color=discord.Color.red()
        )
        embed.add_field(name="🎁 승리 보상", value="**`300 크레딧`** 지급!", inline=False)
        embed.set_footer(text="제한시간 30초 내에 채팅으로 정답을 입력하세요!")
        
        await message.channel.send(embed=embed)

        # 30초 타이머
        async def check_answer_timeout():
            await asyncio.sleep(30)
            if channel_id in active_quizzes and active_quizzes[channel_id]["is_running"]:
                active_quizzes[channel_id]["is_running"] = False
                await message.channel.send(f"⏰ **시간 초과!** 두 분 모두 정답을 맞히지 못했습니다. (정답: **`{quiz['word']}`**)")

        client.loop.create_task(check_answer_timeout())
        return

    # ==================== ⚔️ 1대1 초성 퀴즈 정답 감지 ====================
    if message.guild and not message.author.bot:
        channel_id = message.channel.id
        if channel_id in active_quizzes and active_quizzes[channel_id]["is_running"]:
            qdata = active_quizzes[channel_id]
            
            # 대결 참가자 2명 중 한 명인지 확인
            if message.author.id in [qdata["p1"], qdata["p2"]]:
                if message.content.strip() == qdata["answer"]:
                    # 퀴즈 종료
                    qdata["is_running"] = False
                    
                    # 승자 보상 지급
                    user_id = str(message.author.id)
                    guild_id = str(message.guild.id)
                    u_data = get_user(guild_id, user_id)
                    reward = 300
                    u_data["points"] += reward
                    save_data()
                    
                    loser_id = qdata["p2"] if message.author.id == qdata["p1"] else qdata["p1"]
                    await message.reply(
                        f"🏆 **승리!** {message.author.mention}님이 <@{loser_id}>님보다 먼저 정답을 맞히셨습니다!\n"
                        f"🎯 정답: **`{qdata['answer']}`** | 보상: **`+{reward:,} 크레딧`** 지급 완료!"
                    )
                    return
    # =========================================================================

    # ==================== 📈 레벨링 & 경험치 시스템 (DM 알림 버전) ====================
    if message.guild and not message.author.bot:
        user_id = str(message.author.id)
        guild_id = str(message.guild.id)
        
        # 유저별 획득 쿨타임 체크 (60초에 한 번만 XP 획득)
        xp_cooldown_key = f"cooldown:xp:{guild_id}:{user_id}"
        if not r.get(xp_cooldown_key):
            r.set(xp_cooldown_key, "active", ex=60) # 60초 쿨타임
            
            # 유저 데이터 가져오기
            data = get_user(guild_id, user_id)
            if "xp" not in data:
                data["xp"] = 0
            if "level" not in data:
                data["level"] = 0
                
            # 랜덤 XP 획득 (15 ~ 25 사이)
            earned_xp = random.randint(15, 25)
            data["xp"] += earned_xp
            
            current_level = data["level"]
            # 다음 레벨업에 필요한 요구 경험치 공식: 현재 레벨 * 150 + 100
            required_xp = (current_level + 1) * 150 + 100
            
            if data["xp"] >= required_xp:
                data["xp"] -= required_xp
                data["level"] += 1
                new_level = data["level"]
                
                # 레벨업 보상 크레딧 지급 (예: 레벨당 500 크레딧)
                reward_credits = 500
                data["points"] += reward_credits
                save_data()
                
                # 📬 레벨업 축하 메시지를 개인 DM으로 전송
                try:
                    embed = discord.Embed(
                        title="🎉 레벨업 축하드립니다!",
                        description=f"**{message.guild.name}** 서버에서 활발하게 활동하여 **`Lv.{new_level}`**로 레벨이 상승했습니다! 🚀",
                        color=discord.Color.gold(),
                        timestamp=discord.utils.utcnow()
                    )
                    embed.add_field(name="🎁 레벨업 보상", value=f"**`+{reward_credits:,} 크레딧`**이 지급되었습니다!", inline=False)
                    embed.set_footer(text="TOKI Bot 레벨링 시스템")
                    
                    await message.author.send(embed=embed)
                except discord.Forbidden:
                    # 유저의 DM이 닫혀 있어서 전송에 실패한 경우 채널에 조용히 텍스트로 보조 안내 (선택사항)
                    print(f"레벨업 DM 전송 실패: {message.author.name}님의 DM이 닫혀 있습니다.")
            else:
                save_data()
    # =========================================================================

    # 📈 레벨 및 경험치 조회 명령어 (&/레벨 또는 &/랭크)
    if message.content == '&/레벨' or message.content == '&/랭크':
        target = message.mentions[0] if message.mentions else message.author
        data = get_user(message.guild.id, target.id)
        
        current_level = data.get("level", 0)
        current_xp = data.get("xp", 0)
        required_xp = (current_level + 1) * 150 + 100
        
        # 진행률 바 생성 (10칸 기준)
        progress_blocks = int((current_xp / required_xp) * 10) if required_xp > 0 else 0
        progress_blocks = max(0, min(10, progress_blocks))
        bar = "🟩" * progress_blocks + "⬛" * (10 - progress_blocks)
        
        embed = discord.Embed(
            title=f"📊 {target.display_name}님의 레벨 정보",
            color=discord.Color.from_rgb(99, 102, 241)
        )
        if target.avatar:
            embed.set_thumbnail(url=target.avatar.url)
            
        embed.add_field(name="✨ 현재 레벨", value=f"`Lv. {current_level}`", inline=True)
        embed.add_field(name="⭐ 보유 경험치", value=f"`{current_xp:,} / {required_xp:,} XP`", inline=True)
        embed.add_field(name="📈 성장 진행도", value=f"{bar} (`{int((current_xp / required_xp) * 100 if required_xp > 0 else 0)}%`)", inline=False)
        embed.set_footer(text="TOKI Bot 레벨링 시스템")
        
        await message.reply(embed=embed)
        return

    # 🏆 서버 레벨 랭킹 명령어 (&/레벨랭킹 또는 &/랭킹)
    if message.content == '&/레벨랭킹' or message.content == '&/랭킹':
        guild_id = str(message.guild.id)
        if guild_id not in user_data or not user_data[guild_id]:
            await message.reply("📌 아직 서버에 기록된 레벨 데이터가 없습니다.")
            return
            
        # 해당 서버의 유저 데이터 정렬 (레벨 내림차순, XP 내림차순)
        sorted_users = sorted(
            user_data[guild_id].items(),
            key=lambda x: (x[1].get("level", 0), x[1].get("xp", 0)),
            reverse=True
        )
        
        embed = discord.Embed(
            title=f"🏆 {message.guild.name} 서버 레벨 랭킹 TOP 10",
            description="서버 내 활발한 활동을 통한 유저 순위입니다.",
            color=discord.Color.gold(),
            timestamp=discord.utils.utcnow()
        )
        
        rank_desc = ""
        for idx, (uid, u_data) in enumerate(sorted_users[:10], start=1):
            member = message.guild.get_member(int(uid))
            name = member.display_name if member else f"유저(ID:{uid})"
            lv = u_data.get("level", 0)
            xp = u_data.get("xp", 0)
            
            medals = {1: "🥇", 2: "🥈", 3: "🥉"}
            medal = medals.get(idx, f"`{idx}.`")
            
            rank_desc += f"{medal} **{name}** — 레벨 `Lv.{lv}` (XP: `{xp:,}`)\n"
            
        embed.add_field(name="👑 순위표", value=rank_desc if rank_desc else "데이터 없음", inline=False)
        embed.set_footer(text="TOKI Bot 랭킹 시스템")
        
        await message.reply(embed=embed)
        return

    # 🛡️ [역할 부여 명령어] (&/역할부여 [@유저] [역할이름 또는 멘션])
    if message.content.startswith('&/역할부여') or message.content.startswith('&/역할주기'):
        if not message.author.guild_permissions.manage_roles and not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `역할 관리` 권한이 필요합니다.")
            return

        if not message.mentions:
            await message.reply("⚠️ 역할을 부여할 유저를 멘션해 주세요! (예: `&/역할부여 @유저 [역할이름]`)")
            return

        target_member = message.mentions[0]
        args = message.content.split(maxsplit=2)
        
        if len(args) < 3:
            await message.reply("⚠️ 부여할 역할 이름이나 역할을 멘션해 주세요! (예: `&/역할부여 @유저 VIP`)")
            return

        role_input = args[2].strip()
        
        # 역할 찾기 (역할 멘션인 경우 또는 이름/ID인 경우)
        target_role = None
        if message.role_mentions:
            target_role = message.role_mentions[0]
        else:
            if role_input.isdigit():
                target_role = message.guild.get_role(int(role_input))
            else:
                target_role = discord.utils.get(message.guild.roles, name=role_input)

        if not target_role:
            await message.reply(f"❌ 서버에서 **[{role_input}]** 역할을 찾을 수 없습니다. 역할 이름이나 멘션을 다시 확인해 주세요.")
            return

        try:
            await target_member.add_roles(target_role, reason=f"관리자 {message.author.name}에 의한 역할 부여")
            await message.reply(f"✅ **[{target_member.display_name}]**님에게 **[{target_role.name}]** 역할을 성공적으로 부여했습니다! ✨")
        except discord.Forbidden:
            await message.reply("❌ 봇의 권한이 부족하여 해당 역할을 부여할 수 없습니다. (봇의 역할 위치가 부여하려는 역할보다 더 위에 있어야 합니다)")
        except discord.HTTPException as e:
            await message.reply(f"❌ 역할 부여 중 오류가 발생했습니다: {e}")
        return

    # 🛡️ [역할 제거 명령어] (&/역할제거 [@유저] [역할이름 또는 멘션])
    if message.content.startswith('&/역할제거') or message.content.startswith('&/역할뺏기'):
        if not message.author.guild_permissions.manage_roles and not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `역할 관리` 권한이 필요합니다.")
            return

        if not message.mentions:
            await message.reply("⚠️ 역할을 제거할 유저를 멘션해 주세요! (예: `&/역할제거 @유저 [역할이름]`)")
            return

        target_member = message.mentions[0]
        args = message.content.split(maxsplit=2)
        
        if len(args) < 3:
            await message.reply("⚠️ 제거할 역할 이름이나 역할을 멘션해 주세요! (예: `&/역할제거 @유저 VIP`)")
            return

        role_input = args[2].strip()
        
        target_role = None
        if message.role_mentions:
            target_role = message.role_mentions[0]
        else:
            if role_input.isdigit():
                target_role = message.guild.get_role(int(role_input))
            else:
                target_role = discord.utils.get(message.guild.roles, name=role_input)

        if not target_role:
            await message.reply(f"❌ 서버에서 **[{role_input}]** 역할을 찾을 수 없습니다.")
            return

        try:
            await target_member.remove_roles(target_role, reason=f"관리자 {message.author.name}에 의한 역할 제거")
            await message.reply(f"✅ **[{target_member.display_name}]**님의 **[{target_role.name}]** 역할을 성공적으로 회수했습니다!")
        except discord.Forbidden:
            await message.reply("❌ 봇의 권한이 부족하여 해당 역할을 제거할 수 없습니다.")
        except discord.HTTPException as e:
            await message.reply(f"❌ 역할 제거 중 오류가 발생했습니다: {e}")
        return

# ⚙️ 도배/보안 로그 채널 지정 명령어 (&/도배로그채널 [채널멘션]) - [PREMIUM 전용]
    if message.content.startswith('&/도배로그채널'):
        if not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `관리자` 권한이 필요합니다.")
            return

        if not (check_server_owner_premium(message.guild) or check_user_premium(message.author)):
            await message.reply("🔒 **[PREMIUM 전용]** 도배 로그 채널 커스텀 기능은 프리미엄 서버에서만 사용할 수 있습니다! ✨")
            return

        if not message.channel_mentions:
            await message.reply("⚠️ 도배 로그를 기록할 채널을 멘션해 주세요! (예: `&/도배로그채널 #도배로그`)")
            return

        target_channel = message.channel_mentions[0]
        guild_id = str(message.guild.id)
        
        gcfg = guild_config.setdefault(guild_id, {})
        gcfg["spam_log_channel_id"] = str(target_channel.id)
        save_guild_config()

        await message.reply(f"✅ 도배/보안 로그 채널이 {target_channel.mention}(으)로 설정되었습니다!")
        return

    # ⚙️ 음성/보이스 로그 채널 지정 명령어 (&/음성로그채널 [채널멘션]) - [PREMIUM 전용]
    if message.content.startswith('&/음성로그채널') or message.content.startswith('&/보이스로그채널'):
        if not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `관리자` 권한이 필요합니다.")
            return

        if not (check_server_owner_premium(message.guild) or check_user_premium(message.author)):
            await message.reply("🔒 **[PREMIUM 전용]** 음성 로그 채널 커스텀 기능은 프리미엄 서버에서만 사용할 수 있습니다! ✨")
            return

        if not message.channel_mentions:
            await message.reply("⚠️ 음성 로그를 기록할 채널을 멘션해 주세요! (예: `&/음성로그채널 #음성로그`)")
            return

        target_channel = message.channel_mentions[0]
        guild_id = str(message.guild.id)
        
        gcfg = guild_config.setdefault(guild_id, {})
        gcfg["voice_log_channel_id"] = str(target_channel.id)
        save_guild_config()

        await message.reply(f"✅ 음성 로그 채널이 {target_channel.mention}(으)로 설정되었습니다!")
        return

# 🗑️ 데이터 삭제 텍스트 명령어 (&/데이터삭제)
    if message.content == '&/데이터삭제':
        author_id = message.author.id
        guild_id = str(message.guild.id)
        
        view = DeleteConfirmView(author_id, guild_id)
        sent_msg = await message.channel.send(
            f"⚠️ **[{message.author.name}]**님, 정말로 모든 데이터를 영구 삭제하시겠습니까?\n"
            f"삭제되는 항목: 포인트, 주식 자산, 장비/인벤토리, 출퇴근 기록 등\n"
            f"🚨 **이 작업은 복구할 수 없습니다!**",
            view=view
        )
        view.message_obj = sent_msg  # 타임아웃 시 삭제할 메시지 객체 연결
        return

        # 2. 유저 데이터 삭제 진행
        try:
            # 메모리(user_data) 상의 해당 서버 유저 데이터 삭제
            if guild_id in user_data and user_id in user_data[guild_id]:
                del user_data[guild_id][user_id]
                save_data()  # 변경사항 Redis 저장

            # Redis에 저장된 추가 개별 데이터 키 삭제
            keys_to_delete = [
                f"owned_guilds:{user_id}",
                f"user_data:{user_id}",
                f"user_warnings:{user_id}",
                f"timer_start:{user_id}",
                f"timer_total:{user_id}",
                f"work_start:{user_id}"
            ]
            for key in keys_to_delete:
                r.delete(key)

            await message.reply(
                f"🗑️ {message.author.mention}님의 모든 저장 데이터가 성공적으로 영구 삭제되었습니다.\n"
                f"이용해 주셔서 감사합니다."
            )
        except Exception as e:
            print(f"데이터 삭제 처리 중 오류: {e}")
            await message.reply("❌ 데이터 삭제 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.")
        return

    if message.content.startswith('&/환영설정'):
        if not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `관리자` 권한이 필요합니다.")
            return
        if not (check_server_owner_premium(message.guild) or check_user_premium(message.author)):
            await message.reply("🔒 **[PREMIUM 전용]** 맞춤 환영 인사 설정 기능은 프리미엄 서버에서만 사용할 수 있습니다! ✨")
            return
        args = message.content.split(maxsplit=1)
        if len(args) < 2:
            await message.reply("⚠️ 설정할 환영 문구를 입력해 주세요! (예: `&/환영설정 {user}님, 환영합니다!`)")
            return
        gcfg = guild_config.setdefault(str(message.guild.id), {})
        gcfg["welcome_message"] = args[1].strip()
        save_guild_config()
        await message.reply("✅ 맞춤 환영 인사가 설정되었습니다!")
        return

    if message.content.startswith('&/환영채널'):
        if not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `관리자` 권한이 필요합니다.")
            return
        if not (check_server_owner_premium(message.guild) or check_user_premium(message.author)):
            await message.reply("🔒 **[PREMIUM 전용]** 환영 채널 설정 기능은 프리미엄 서버에서만 사용할 수 있습니다! ✨")
            return
        if not message.channel_mentions:
            await message.reply("⚠️ 알림을 보낼 채널을 멘션해 주세요! (예: `&/환영채널 #웰컴`)")
            return
        gcfg = guild_config.setdefault(str(message.guild.id), {})
        gcfg["welcome_channel_id"] = str(message.channel_mentions[0].id)
        save_guild_config()
        await message.reply("✅ 환영 채널이 지정되었습니다!")
        return

    if message.content.startswith('&/환영이미지') or message.content.startswith('&/환영gif'):
        if not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `관리자` 권한이 필요합니다.")
            return
        if not (check_server_owner_premium(message.guild) or check_user_premium(message.author)):
            await message.reply("🔒 **[PREMIUM 전용]** 환영 GIF 설정 기능은 프리미엄 서버에서만 사용할 수 있습니다! ✨")
            return
        args = message.content.split(maxsplit=1)
        if len(args) < 2:
            await message.reply("⚠️ 이미지 링크나 '삭제'를 입력해 주세요!")
            return
        gcfg = guild_config.setdefault(str(message.guild.id), {})
        if args[1].strip() in ["삭제", "초기화", "none"]:
            gcfg.pop("welcome_image", None)
            save_guild_config()
            await message.reply("✅ 환영 이미지가 초기화되었습니다.")
            return
        gcfg["welcome_image"] = args[1].strip()
        save_guild_config()
        await message.reply("✅ 환영 이미지(GIF)가 설정되었습니다!")
        return

    if message.content.startswith('&/로그채널'):
        if not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `관리자` 권한이 필요합니다.")
            return
        if not (check_server_owner_premium(message.guild) or check_user_premium(message.author)):
            await message.reply("🔒 **[PREMIUM 전용]** 모더레이션 로그 채널 지정은 프리미엄 서버 전용 기능입니다! ✨")
            return
        if not message.channel_mentions:
            await message.reply("⚠️ 로그 채널을 멘션해 주세요! (예: `&/로그채널 #로그`)")
            return
        gcfg = guild_config.setdefault(str(message.guild.id), {})
        gcfg["log_channel_id"] = str(message.channel_mentions[0].id)
        save_guild_config()
        await message.reply("✅ 모더레이션 로그 채널이 지정되었습니다!")
        return

    if message.content.startswith('&/채팅로그채널'):
        if not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용하려면 `관리자` 권한이 필요합니다.")
            return
        if not message.channel_mentions:
            await message.reply("⚠️ 채팅 로그를 기록할 채널을 멘션해 주세요! (예: `&/채팅로그채널 #채팅로그`)")
            return
        gcfg = guild_config.setdefault(str(message.guild.id), {})
        gcfg["chat_log_channel_id"] = str(message.channel_mentions[0].id)
        save_guild_config()
        await message.reply(f"✅ 채팅(삭제/수정) 로그 채널이 {message.channel_mentions[0].mention}(으)로 설정되었습니다!")
        return

    # 7. '&/닉네임' (또는 '&/별명') 명령어 - 유저 서버 별명 변경
    if message.content.startswith('&/닉네임') or message.content.startswith('&/별명'):
        if not message.author.guild_permissions.manage_nicknames and not message.author.guild_permissions.administrator:
            await message.reply("❌ 이 명령어를 사용할 권한이 없습니다. (**별명 관리** 또는 **관리자** 권한이 필요합니다.)")
            return

        parts = message.content.split(' ', 2)
        
        if len(parts) < 3:
            await message.reply("⚠️ **사용법:** `&/닉네임 [@유저 또는 ID] [변경할 별명]` (별명을 비우려면 '기본'이라고 입력하세요)")
            return

        target_input = parts[1]
        new_nick = parts[2].strip()

        target_member = None
        if message.mentions:
            target_member = message.mentions[0]
        else:
            clean_id = target_input.replace('<@!', '').replace('<@', '').replace('>', '')
            if clean_id.isdigit():
                target_member = message.guild.get_member(int(clean_id))

        if not target_member:
            await message.reply("❌ 대상 유저를 찾을 수 없습니다. 올바른 유저를 멘션하거나 ID를 입력해주세요.")
            return

        try:
            if new_nick == "기본":
                await target_member.edit(nick=None, reason=f"관리자 {message.author}에 의한 별명 초기화")
                await message.reply(f"✅ 성공적으로 **{target_member.display_name}** 님의 별명을 **초기화**했습니다.")
                nickname_display = "기본값"
            else:
                await target_member.edit(nick=new_nick, reason=f"관리자 {message.author}에 의한 별명 변경")
                await message.reply(f"✅ 성공적으로 **{target_member.display_name}** 님의 별명을 **[{new_nick}]**(으)로 변경했습니다.")
                nickname_display = new_nick

            # 📝 모더레이션 로그 기록
            await send_mod_log(
                message.guild,
                "✏️ 닉네임 변경",
                f"**대상:** {target_member.mention} (`{target_member.id}`)\n**변경 닉네임:** {nickname_display}\n**관리자:** {message.author.mention}"
            )
        except discord.Forbidden:
            await message.reply("❌ 권한이 부족하여 해당 유저의 별명을 바꿀 수 없습니다. (봇의 역할 위치가 대상 유저보다 위에 있어야 합니다.)")
        except Exception as e:
            await message.reply(f"❌ 별명을 변경하는 중 오류가 발생했습니다: {e}")

    # 6. '&/도움' 명령어
    if message.content == '&/도움':
        if not bot_config.get("help", True):
            await message.reply("❌️ 이 명령어는 현재 해당 서버 관리자에 의해 **비활성화**되어 있습니다.")
            return

        embed = discord.Embed(
            title="🤖 TOKI 봇 명령어 도움말",
            description="TOKI 봇에서 이용 가능한 전체 명령어 안내입니다. 접두사는 `&/` 입니다.",
            color=discord.Color.gold()
        )
        
        embed.add_field(
            name="📊 내 정보 & 경제 시스템",
            value="`&/내정보` (또는 `&/돈`) - 잔액, 장비, 가입일 확인\n"
                  "`&/출석` (또는 `&/출첵`) - 매일 출석체크 및 크레딧 획득\n"
                  "`&/보급상자` (또는 `&/상자`) - 프리미엄 전용 보급 상자 개봉\n"
                  "`&/주식` (또는 `&/시장`) - 실시간 모의주식 시세 및 뉴스 확인\n"
                  "`&/매수 [종목] [수량]` / `&/매도 [종목] [수량/전부]` - 주식 거래\n"
                  "`&/풀매수 [종목]` / `&/풀매도 [종목]` - 전 재산 주식 매수/매도\n"
                  "`&/내주식` (또는 `&/보유주식`) - 보유 포트폴리오 및 손익 조회",
            inline=False
        )
        
        embed.add_field(
            name="🎮 미니게임 & 오락",
            value="`&/주사위 [최소] [최대]` - 숫자 주사위 굴리기\n"
                  "`&/골라 [선택지1] [선택지2] ...` - 무작위 선택지 추천\n"
                  "`&/강화 [장비이름]` - 포인트를 소모해 장비 강화\n"
                  "`&/내장비` (또는 `&/인벤토리`) - 보유 장비 및 레벨 확인\n"
                  "`&/장비삭제 [장비이름]` - 장비 처분\n"
                  "`&/초성퀴즈 [@유저]` - 1대1 초성 퀴즈 대결",
            inline=False
        )

        embed.add_field(
            name="⏱️ 집중 및 출퇴근 관리",
            value="`&/출근` / `&/퇴근` - 프리미엄 서버 출퇴근(집중 시간) 기록\n"
                  "`&/타이머시작` / `&/타이머종료` / `&/타이머초기화` - 개인 타이머 측정\n"
                  "`&/실적확인` (또는 `&/내실적`) - 텍스트/음성 활동 실적 조회",
            inline=False
        )

        embed.add_field(
            name="🎫 티켓 & 인증 시스템",
            value="`&/인증` 및 `&/코드 [번호]` - 채널 이용 본인 인증\n"
                  "`&/미인증역할설정` / `&/인증역할설정` (관리자) - 인증 역할 지정\n"
                  "`&/포스타입티켓패널` (관리자) - 포스타입 멤버십 인증 패널 생성\n"
                  "`&/티켓패널` (관리자) - 1:1 고객센터 티켓 패널 생성",
            inline=False
        )
        
        embed.add_field(
            name="🗳️ 유틸리티 & 찬반 투표",
            value="`&/서버정보` (또는 `&/서버`) - 서버 상세 정보 확인\n"
                  "`&/유저정보 [@유저]` - 유저 프로필 및 보유 역할 확인\n"
                  "`&/투표 [내용]` / `&/투표종료 [링크]` - 찬반 투표 생성 및 집계\n"
                  "`&/생일등록 [MM-DD]` / `&/생일목록` - 생일 등록 및 명단 조회\n"
                  "`&/할일추가` / `&/할일목록` / `&/할일완료` - 개인 할 일 관리",
            inline=False
        )

        embed.add_field(
            name="🛡️ 모더레이션 & 서버 관리",
            value="`&/청소 [개수]` - 메시지 일괄 삭제\n"
                  "`&/강퇴 [@유저] [사유]` / `&/차단 [@유저] [사유]` - 멤버 처벌\n"
                  "`&/뮤트 [@유저] [시간] [사유]` / `&/언뮤트` - 타임아웃 설정/해제\n"
                  "`&/닉네임 [@유저] [변경할별명]` - 유저의 서버 별명 변경 (기본 입력시 초기화)\n"
                  "`&/경고 [@유저] [사유]` / `&/경고확인` / `&/경고차감` - 경고 누적 관리\n"
                  "`&/잠금` / `&/잠금해제` - 채널 채팅 통제\n"
                  "`&/슬로우 [초]` - 채널 슬로우모션 설정\n"
                  "`&/역할부여` / `&/역할제거` - 유저 역할 관리",
            inline=False
        )

        embed.add_field(
            name="⚙️ 로그 & 환경 설정 (관리자)",
            value="`&/로그채널 [#채널]` - 모더레이션 로그 채널 지정\n"
                  "`&/채팅로그채널 [#채널]` - 메시지 삭제/수정 로그 채널 지정\n"
                  "`&/도배로그채널` / `&/음성로그채널` - 도배 및 음성 로그 채널 지정\n"
                  "`&/환영설정` / `&/환영채널` / `&/환영이미지` - 맞춤 환영 인사 설정\n"
                  "`&/총관리자추가` / `&/소속관리자추가` / `&/부서현황` - 부서별 관리 체계",
            inline=False
        )

        avatar_url = message.author.avatar.url if message.author.avatar else message.author.default_avatar.url
        embed.set_footer(text=f"요청자: {message.author.display_name}", icon_url=avatar_url)
        
        await message.reply(embed=embed)

# ==================== ⏰ 주간 자동 정산 루프 ====================
from datetime import datetime, timedelta

@tasks.loop(hours=6)  # 6시간마다 체크하여 월요일 중 누락 방지
async def weekly_monday_settlement():
    now = datetime.now()
    # 월요일인지 확인
    if now.weekday() == 0:
        # 이번 주 주차 고유 키 생성 (예: "settlement_done:2026-W48")
        current_week_key = f"settlement_done:{now.strftime('%Y-W%U')}"
        
        # 이번 주에 아직 정산이 실행되지 않았다면 실행
        if not r.exists(current_week_key):
            print(f"[주간 정산] {current_week_key} 주차 부서별 주간 리포트 정산을 시작합니다.")
            
            try:
                for guild in client.guilds:
                    guild_id = str(guild.id)
                    
                    sub_keys = r.keys(f"department:sub_admins:{guild_id}:*")
                    
                    for sub_key in sub_keys:
                        dept_name = sub_key.decode('utf-8').split(":")[-1] if isinstance(sub_key, bytes) else sub_key.split(":")[-1]
                        
                        main_admins_key = f"department:main_admins:{guild_id}:{dept_name}"
                        sub_admins_key = f"department:sub_admins:{guild_id}:{dept_name}"
                        
                        main_admin_ids = r.smembers(main_admins_key)
                        sub_admin_ids = r.smembers(sub_admins_key)
                        
                        if not main_admin_ids or not sub_admin_ids:
                            continue

                        report_lines = []
                        for s_id in sub_admin_ids:
                            s_id_str = s_id.decode('utf-8') if isinstance(s_id, bytes) else str(s_id)
                            member = guild.get_member(int(s_id_str))
                            if not member or member.bot:
                                continue
                                
                            member_chat = 0
                            member_voice_sec = 0
                            
                            for i in range(1, 8):
                                d_str = (now - timedelta(days=i)).strftime("%Y-%m-%d")
                                c_key = f"activity:chat:{guild_id}:{s_id_str}:{d_str}"
                                v_key = f"activity:voice:{guild_id}:{s_id_str}:{d_str}"
                                
                                member_chat += int(r.get(c_key) or 0)
                                member_voice_sec += int(r.get(v_key) or 0)
                                
                            vm, vs = divmod(member_voice_sec, 60)
                            vh, vm = divmod(vm, 60)
                            report_lines.append(f"• **{member.display_name}**: 채팅 `{member_chat:,}회` | 음성 `{vh}시간 {vm}분`")

                        report_text = "\n".join(report_lines) if report_lines else "지난주 활동 내역이 없습니다."
                        if len(report_text) > 1000:
                            report_text = report_text[:1000] + "\n...(이하 생략)"
                            
                        embed = discord.Embed(
                            title=f"📋 [{guild.name}] {dept_name} 부서원 주간 활동 리포트",
                            description=f"지난 일주일간 우리 부서 소속 관리자들의 활동 집계 결과입니다.",
                            color=discord.Color.gold(),
                            timestamp=discord.utils.utcnow()
                        )
                        embed.add_field(name="👥 부서원 활동 내역", value=report_text, inline=False)
                        embed.set_footer(text="TOKI Bot 부서별 주간 자동 정산 시스템")
                        
                        for m_id in main_admin_ids:
                            m_id_str = m_id.decode('utf-8') if isinstance(m_id, bytes) else str(m_id)
                            admin_member = guild.get_member(int(m_id_str))
                            if not admin_member:
                                try:
                                    admin_member = await guild.fetch_user(int(m_id_str))
                                except:
                                    continue
                                    
                            try:
                                await admin_member.send(embed=embed)
                            except Exception as e:
                                print(f"부서 {dept_name} 총관리자(ID: {m_id_str}) DM 전송 실패: {e}")

                # 이번 주 정산 완료 마크를 Redis에 저장 (유효기간 10일 = 864000초)
                r.set(current_week_key, "done", ex=864000)
                print("[주간 정산 완료] 모든 부서의 주간 리포트가 성공적으로 발송되었습니다.")
                
            except Exception as e:
                print(f"주간 정산 루프 실행 중 오류 발생: {e}")

@weekly_monday_settlement.before_loop
async def before_weekly_loop():
    await client.wait_until_ready()

# 🔨 주간 강화 데이터 초기화 루프 (Redis 주차 체크 안전 버전)
@tasks.loop(hours=6)  # 6시간마다 체크하여 누락 방지
async def weekly_enhance_reset_loop():
    now = datetime.now()
    
    # 월요일인지 확인 (weekday() == 0)
    if now.weekday() == 0:
        # 이번 주의 고유 키 생성 (예: "reset_done:2026-W48")
        current_week_key = f"reset_done:{now.strftime('%Y-W%U')}"
        
        # 이번 주에 아직 초기화가 실행되지 않았다면 실행
        if not r.exists(current_week_key):
            print(f"[주간 리셋] {current_week_key} 주차 강화 데이터 초기화를 시작합니다.")
            
            try:
                for guild_id in user_data:
                    for user_id in user_data[guild_id]:
                        user_data[guild_id][user_id]["items"] = {"기본 장비": {"level": 0}}
                        user_data[guild_id][user_id]["equipped"] = "기본 장비"
                
                save_data()
                
                # 이번 주 초기화 완료 마크를 Redis에 저장 (유효기간 10일 = 864000초)
                r.set(current_week_key, "done", ex=864000)
                print("[주간 리셋 완료] 모든 유저의 장비 레벨이 초기화되었습니다.")
                
            except Exception as e:
                print(f"주간 강화 데이터 초기화 중 오류 발생: {e}")

@weekly_enhance_reset_loop.before_loop
async def before_enhance_reset_loop():
    await client.wait_until_ready()

# ⏳ [자동 퇴장 시스템] 30일 동안 활동이 없는 서버를 자동으로 탈퇴하는 루프
@tasks.loop(hours=24)
async def check_inactive_guilds():
    await client.wait_until_ready()
    current_time = time.time()
    THIRTY_DAYS = 30 * 24 * 60 * 60  # 30일을 초(second)로 환산
    
    for guild in client.guilds:
        guild_id = str(guild.id)
        
        # 본사(메인) 서버는 절대 자동 퇴장당하지 않도록 예외 처리 (필요시 ID 변경)
        MAIN_GUILD_ID = 1565015387467419708
        if guild.id == MAIN_GUILD_ID:
            continue
            
        last_active_key = f"guild_last_active:{guild_id}"
        last_active_raw = r.get(last_active_key)
        
        # 기록이 없다면 봇이 처음 들어왔을 때(joined_at) 또는 현재 시각을 기준으로 등록
        if not last_active_raw:
            joined_timestamp = guild.me.joined_at.timestamp() if (guild.me and guild.me.joined_at) else current_time
            r.set(last_active_key, joined_timestamp)
            continue
            
        last_active_time = float(last_active_raw)
        
        # 30일 동안 활동이 없는지 확인
        if current_time - last_active_time > THIRTY_DAYS:
            print(f"[자동 퇴장] '{guild.name}'(ID: {guild_id}) 서버에서 30일 동안 활동이 없어 자동으로 퇴장합니다.")
            try:
                # 퇴장 전 시스템 채널에 안내 메시지 시도 (권한이 없거나 실패할 수 있으므로 예외 처리)
                if guild.system_channel:
                    try:
                        await guild.system_channel.send("🤖 30일 동안 봇 사용 기록이 없어 TOKI 봇이 자동으로 서버를 떠납니다. 이용해주셔서 감사합니다!")
                    except Exception:
                        pass
                
                # 서버 나가기 실행 (이때 기존에 작성해둔 on_guild_remove 이벤트가 자동으로 호출되어 데이터가 깔끔하게 청소됩니다!)
                await guild.leave()
            except Exception as e:
                print(f"[자동 퇴장 오류] '{guild.name}' 서버 퇴장 중 에러 발생: {e}")

@check_inactive_guilds.before_loop
async def before_inactive_loop():
    await client.wait_until_ready()

# ==================== 7. 자동 이중화(Failover) 및 웹 서버/봇 동시 실행부 ====================
if __name__ == '__main__':
    import os
    port = int(os.environ.get("PORT", 5000))
    
    # 1. Flask 웹 서버는 항상 백그라운드로 실행 (웹사이트 및 로그인 유지)
    threading.Thread(target=lambda: app.run(host='0.0.0.0', port=port, debug=False, use_reloader=False)).start()
    
    # 2. Render 환경인지 확인 (Render에는 환경변수에 'RENDER'가 포함됩니다)
    is_render = os.environ.get("RENDER", False)
    
    if is_render:
        print("☁️ [Render 클라우드 환경 감지] VSCodroid 생존 신호 모니터링을 시작합니다...")
        
        def run_backup_bot():
            while True:
                try:
                    # 폰(VSCodroid)이 살아있는지 확인 (신호 체크)
                    is_vscodroid_alive = r.get("vscodroid_alive")
                    
                    if is_vscodroid_alive:
                        # 폰이 켜져 있으면 렌더는 로그인을 양보하고 25초 대기
                        import time
                        time.sleep(25)
                    else:
                        # 폰 신호가 끊겼다면 렌더가 대장을 이어받아 봇 실행!
                        print("🚀 [Failover 감지] VSCodroid 신호가 없습니다! Render 서버가 봇을 활성화합니다.")
                        TOKEN = os.environ.get("DISCORD_TOKEN")
                        client.run(TOKEN)
                        break
                except Exception as e:
                    print(f"백업 봇 모니터링 오류: {e}")
                    import time
                    time.sleep(10)

        # 백그라운드 스레드에서 폰 상태를 감시
        threading.Thread(target=run_backup_bot, daemon=True).start()
        
        # 메인 스레드가 꺼지지 않도록 유지
        import time
        while True:
            time.sleep(3600)
            
    else:
        # 📱 VSCodroid(핸드폰)에서 직접 실행한 경우 (무조건 1순위 대장)
        print("📱 [VSCodroid 메인 환경] 1순위 대장 봇으로 구동을 시작합니다.")
        
        # 폰이 켜져 있는 동안 10초마다 Redis에 생존 신호 전송 (유효기간 25초)
        def send_heartbeat():
            while True:
                try:
                    r.set("vscodroid_alive", "active", ex=25)
                except Exception as e:
                    print(f"하트비트 전송 오류: {e}")
                import time
                time.sleep(10)
                
        threading.Thread(target=send_heartbeat, daemon=True).start()
        
        TOKEN = os.environ.get("DISCORD_TOKEN")
        client.run(TOKEN)