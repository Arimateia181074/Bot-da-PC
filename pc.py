import os
import time
import math
import json
import datetime as dt
from typing import Optional, Dict, Any, List, Tuple

import requests
import discord
from discord import app_commands

# =========================
# TOKEN (arquivo local)
# =========================
def load_token() -> str:
    path = os.path.join(os.path.dirname(__file__), "token.txt")

    if not os.path.exists(path):
        raise RuntimeError(
            "Arquivo token.txt não encontrado.\n"
            "Crie um arquivo token.txt na mesma pasta do pc.py\n"
            "e cole o BOT TOKEN dentro."
        )

    with open(path, "r", encoding="utf-8") as f:
        token = f.read().strip()

    token = token.replace("\n", "").replace("\r", "").strip()

    if len(token) < 50:
        raise RuntimeError(
            "Token inválido ou incompleto em token.txt.\n"
            "Use o token da aba Bot no Discord Developer Portal."
        )

    return token

def token_fingerprint(token: str) -> str:
    return f"len={len(token)} start={token[:6]}...end={token[-6:]}"


# =========================
# Roblox APIs
# =========================
USERS_API = "https://users.roblox.com"
BADGES_API = "https://badges.roblox.com"
FRIENDS_API = "https://friends.roblox.com"
GROUPS_API = "https://groups.roblox.com"

HEADERS = {"User-Agent": "Mozilla/5.0 (RobloxInvestigativeBot/1.0)"}

# =========================
# INVESTIGAÇÃO CONFIG
# =========================
MAX_CONNECTIONS_EACH_KIND = 120
MAX_PAGES_EACH_KIND = 2
DEEP_BADGES_CHECK = 25
SLEEP_BETWEEN_CALLS = 0.06
HTTP_TIMEOUT = 20
HTTP_RETRIES = 4

DEFAULT_SECURITY_KEYWORDS = [
    "exercito", "exército", "eb", "army", "military", "marinha", "navy", "aeronautica", "aeronáutica",
    "policia", "polícia", "pm", "pf", "prf", "pc", "bombeiro", "bombeiros", "força", "forca",
    "guard", "troop", "batalhao", "batalhão", "brigada", "especial", "elite"
]

WATCHLIST_PATH = os.path.join(os.path.dirname(__file__), "groups_watchlist.json")

# =========================
# DISCORD: limite 2000 chars
# =========================
DISCORD_MSG_LIMIT = 2000

def chunk_text(text: str, limit: int = DISCORD_MSG_LIMIT) -> List[str]:
    """Divide um texto em pedaços <= limit, preferindo quebrar em \\n."""
    text = text or ""
    chunks: List[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        chunks.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        chunks.append(text)
    return chunks

async def send_long_followup(interaction: discord.Interaction, text: str):
    """Envia followups em partes (evita erro 2000 chars)."""
    parts = chunk_text(text, DISCORD_MSG_LIMIT)
    if not parts:
        return
    await interaction.followup.send(parts[0])
    for p in parts[1:]:
        await interaction.followup.send(p)


# =========================
# HTTP helpers (com retry)
# =========================
def _safe_json(resp: requests.Response) -> dict:
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {"data": data}
    except Exception:
        raise RuntimeError(f"Resposta não-JSON em {resp.url}: {(resp.text or '')[:200]}")

def http_get_json(url: str, session: requests.Session, params: Optional[dict] = None) -> dict:
    backoff = 0.6
    last_err: Optional[Exception] = None

    for _ in range(HTTP_RETRIES + 1):
        try:
            r = session.get(url, params=params, timeout=HTTP_TIMEOUT, headers=HEADERS)
        except requests.RequestException as e:
            last_err = e
            time.sleep(backoff)
            backoff = min(6.0, backoff * 2)
            continue

        if r.status_code == 429:
            last_err = RuntimeError(f"HTTP 429 (rate limit) em {r.url}")
            time.sleep(backoff)
            backoff = min(6.0, backoff * 2)
            continue

        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code} em {r.url}: {r.text[:200]}")

        return _safe_json(r)

    raise last_err or RuntimeError("Falha HTTP GET")

def http_post_json(url: str, session: requests.Session, payload: dict) -> dict:
    backoff = 0.6
    last_err: Optional[Exception] = None

    for _ in range(max(1, HTTP_RETRIES) + 1):
        try:
            r = session.post(url, json=payload, timeout=HTTP_TIMEOUT, headers=HEADERS)
        except requests.RequestException as e:
            last_err = e
            time.sleep(backoff)
            backoff = min(6.0, backoff * 2)
            continue

        if r.status_code == 429:
            last_err = RuntimeError(f"HTTP 429 (rate limit) em {r.url}")
            time.sleep(backoff)
            backoff = min(6.0, backoff * 2)
            continue

        if r.status_code >= 400:
            raise RuntimeError(f"HTTP {r.status_code} em {r.url}: {r.text[:200]}")

        return _safe_json(r)

    raise last_err or RuntimeError("Falha HTTP POST")


# =========================
# Roblox core
# =========================
def parse_iso_utc(s: str) -> dt.datetime:
    return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))

def account_age_days(created: dt.datetime) -> int:
    now = dt.datetime.now(dt.timezone.utc)
    return max(0, math.floor((now - created).total_seconds() / 86400))

def get_user_id(username: str, session: requests.Session) -> int:
    data = http_post_json(
        f"{USERS_API}/v1/usernames/users",
        session,
        {"usernames": [username], "excludeBannedUsers": False},
    )
    users = data.get("data", [])
    if not users:
        raise RuntimeError("Usuário Roblox não encontrado.")
    return int(users[0]["id"])

def get_user_profile(user_id: int, session: requests.Session) -> dict:
    return http_get_json(f"{USERS_API}/v1/users/{user_id}", session)

def get_user_created(user_id: int, session: requests.Session) -> dt.datetime:
    data = get_user_profile(user_id, session)
    return parse_iso_utc(data["created"])

def count_badges(user_id: int, session: requests.Session) -> int:
    url = f"{BADGES_API}/v1/users/{user_id}/badges"
    cursor = None
    total = 0

    while True:
        params = {"limit": 100}
        if cursor:
            params["cursor"] = cursor

        data = http_get_json(url, session, params)
        total += len(data.get("data", []))

        cursor = data.get("nextPageCursor")
        if not cursor:
            break

        time.sleep(0.10)

    return total


# =========================
# Conexões (alts)
# =========================
def list_connections(user_id: int, kind: str, session: requests.Session) -> List[Dict[str, Any]]:
    if kind not in ("friends", "followers", "followings"):
        raise ValueError("kind inválido")

    url = f"{FRIENDS_API}/v1/users/{user_id}/{kind}"
    cursor = None
    out: List[Dict[str, Any]] = []

    for _ in range(MAX_PAGES_EACH_KIND):
        params = {"limit": 100, "sortOrder": "Desc"}
        if cursor:
            params["cursor"] = cursor

        data = http_get_json(url, session, params)
        items = data.get("data", [])
        if isinstance(items, list):
            out.extend(items)

        cursor = data.get("nextPageCursor")
        if not cursor:
            break

        time.sleep(0.20)

    return out[:MAX_CONNECTIONS_EACH_KIND]

def normalize_username(name: str) -> str:
    return "".join(ch.lower() for ch in name.strip() if ch.isalnum())

def username_similarity(a: str, b: str) -> float:
    a = normalize_username(a)
    b = normalize_username(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if len(a) < 3 or len(b) < 3:
        return 0.0

    def trigrams(s: str) -> set:
        return {s[i:i+3] for i in range(len(s) - 2)}

    ta = trigrams(a)
    tb = trigrams(b)
    inter = len(ta & tb)
    union = len(ta | tb)
    return inter / union if union else 0.0

def score_alt_suspicion(
    age_days: int,
    is_banned: Optional[bool],
    badges_total: Optional[int],
    sim_name: float,
) -> Tuple[int, List[str]]:
    score = 0
    reasons: List[str] = []

    if age_days < 7:
        score += 55; reasons.append("muito nova (<7d)")
    elif age_days < 30:
        score += 40; reasons.append("nova (<30d)")
    elif age_days < 90:
        score += 20; reasons.append("recente (<90d)")

    if is_banned is True:
        score += 35; reasons.append("marcada como banida")

    if badges_total is not None:
        if age_days < 30 and badges_total == 0:
            score += 20; reasons.append("0 badges (conta nova)")
        elif age_days < 30 and badges_total <= 5:
            score += 10; reasons.append("poucos badges (conta nova)")

    if sim_name >= 0.60:
        score += 20; reasons.append(f"nome muito parecido (sim {sim_name:.2f})")
    elif sim_name >= 0.45:
        score += 10; reasons.append(f"nome parecido (sim {sim_name:.2f})")

    score = max(0, min(100, score))
    return score, reasons

def investigate_connections(target_user_id: int, target_username: str, session: requests.Session) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    merged: Dict[int, Dict[str, Any]] = {}

    for kind in ("friends", "followers", "followings"):
        items = list_connections(target_user_id, kind, session)
        counts[kind] = len(items)

        for it in items:
            uid = it.get("id")
            if not uid:
                continue
            uid_i = int(uid)

            username = it.get("name") or f"User {uid_i}"
            display = it.get("displayName")

            if uid_i not in merged:
                merged[uid_i] = {
                    "user_id": uid_i,
                    "username": username,
                    "display_name": display,
                    "kinds": set([kind]),
                    "age_days": None,
                    "is_banned": None,
                    "badges_total": None,
                    "name_similarity": 0.0,
                    "score": 0,
                    "reasons": [],
                }
            else:
                merged[uid_i]["kinds"].add(kind)

    # perfil + similaridade
    for uid_i, obj in merged.items():
        try:
            prof = get_user_profile(uid_i, session)
            obj["username"] = prof.get("name") or obj["username"]
            obj["display_name"] = prof.get("displayName") or obj["display_name"] or obj["username"]

            created_str = prof.get("created")
            obj["is_banned"] = prof.get("isBanned")
            if created_str:
                created = parse_iso_utc(created_str)
                obj["age_days"] = account_age_days(created)

            obj["name_similarity"] = username_similarity(obj["username"], target_username)
        except Exception:
            pass
        time.sleep(SLEEP_BETWEEN_CALLS)

    # deep-check badges nos mais novos/parecidos
    candidates = [v for v in merged.values() if isinstance(v.get("age_days"), int)]
    candidates.sort(key=lambda x: (x["age_days"], -(x.get("name_similarity") or 0.0)))

    checked = 0
    for obj in candidates:
        if checked >= DEEP_BADGES_CHECK:
            break
        if obj["age_days"] is None:
            continue

        sim = obj.get("name_similarity") or 0.0
        if obj["age_days"] > 90 and sim < 0.45:
            continue

        try:
            obj["badges_total"] = count_badges(obj["user_id"], session)
        except Exception:
            obj["badges_total"] = None

        checked += 1
        time.sleep(SLEEP_BETWEEN_CALLS)

    suspects: List[Dict[str, Any]] = []
    for obj in merged.values():
        if obj["age_days"] is None:
            continue

        score, reasons = score_alt_suspicion(
            age_days=int(obj["age_days"]),
            is_banned=obj.get("is_banned"),
            badges_total=obj.get("badges_total"),
            sim_name=float(obj.get("name_similarity") or 0.0),
        )
        obj["score"] = score
        obj["reasons"] = reasons

        if score >= 25:
            obj["kinds"] = "+".join(sorted(list(obj["kinds"])))
            suspects.append(obj)

    suspects.sort(key=lambda x: x["score"], reverse=True)

    return {
        "counts": counts,
        "dedup_total": len(merged),
        "deep_badges_checked": checked,
        "suspects": suspects[:12],
    }


# =========================
# Grupos (privado vs público)
# =========================
def load_groups_watchlist() -> Dict[str, Any]:
    if not os.path.exists(WATCHLIST_PATH):
        return {
            "security_keywords": DEFAULT_SECURITY_KEYWORDS,
            "allowed_groups": [],
            "rival_groups": [],
            "rival_keywords": []
        }
    try:
        with open(WATCHLIST_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {
            "security_keywords": data.get("security_keywords", DEFAULT_SECURITY_KEYWORDS),
            "allowed_groups": data.get("allowed_groups", []),
            "rival_groups": data.get("rival_groups", []),
            "rival_keywords": data.get("rival_keywords", []),
        }
    except Exception:
        return {
            "security_keywords": DEFAULT_SECURITY_KEYWORDS,
            "allowed_groups": [],
            "rival_groups": [],
            "rival_keywords": []
        }

def list_user_groups(user_id: int, session: requests.Session) -> List[Dict[str, Any]]:
    url = f"{GROUPS_API}/v1/users/{user_id}/groups/roles"
    data = http_get_json(url, session)
    return data.get("data", []) if isinstance(data.get("data", []), list) else []

def _contains_any(text: str, keywords: List[str]) -> bool:
    t = (text or "").lower()
    return any(k.lower() in t for k in keywords if k)

def investigate_groups(user_id: int, session: requests.Session) -> Dict[str, Any]:
    wl = load_groups_watchlist()
    security_keywords: List[str] = wl["security_keywords"]
    allowed_groups: List[int] = [int(x) for x in wl["allowed_groups"]]
    rival_groups: List[int] = [int(x) for x in wl["rival_groups"]]
    rival_keywords: List[str] = wl["rival_keywords"]

    groups = list_user_groups(user_id, session)

    # Regra pedida: se vazio, só menciona que pode estar privado/oculto
    if not groups:
        return {
            "status": "HIDDEN_OR_NONE",
            "note": "Grupos não visíveis pela API (podem estar privados/ocultos ou o usuário pode não ter grupos).",
            "security_groups": [],
            "conflicts": [],
            "total_groups": 0,
            "total_security_groups": 0,
        }

    security_groups: List[Dict[str, Any]] = []
    conflicts: List[Dict[str, Any]] = []

    for row in groups:
        g = row.get("group", {}) or {}
        role = row.get("role", {}) or {}

        gid = g.get("id")
        gname = g.get("name") or ""
        rname = role.get("name") or ""

        if not gid:
            continue

        if _contains_any(gname, security_keywords):
            entry = {"group_id": int(gid), "group_name": gname, "role_name": rname}
            security_groups.append(entry)

            if int(gid) in rival_groups:
                conflicts.append({**entry, "level": "FORTE", "why": "grupo marcado como rival (ID)"})
            elif rival_keywords and _contains_any(gname, rival_keywords):
                conflicts.append({**entry, "level": "FORTE", "why": "nome bate com keyword rival"})

    non_allowed_security = [g for g in security_groups if g["group_id"] not in allowed_groups]
    if len(non_allowed_security) >= 2:
        conflicts.append({
            "group_id": 0,
            "group_name": "Múltiplos grupos de segurança",
            "role_name": "",
            "level": "MÉDIO",
            "why": f"{len(non_allowed_security)} grupos de segurança (fora da allowlist)",
        })

    return {
        "status": "PUBLIC_VISIBLE",
        "note": "",
        "security_groups": security_groups[:15],
        "conflicts": conflicts[:10],
        "total_groups": len(groups),
        "total_security_groups": len(security_groups),
    }


# =========================
# Análise
# =========================
def analyze_account(username: str) -> Dict[str, Any]:
    with requests.Session() as session:
        user_id = get_user_id(username, session)
        created = get_user_created(user_id, session)
        age_days = account_age_days(created)
        badges = count_badges(user_id, session)

        conn = investigate_connections(user_id, username, session)
        groups_info = investigate_groups(user_id, session)

        return {
            "username": username,
            "user_id": user_id,
            "age_days": age_days,
            "badges": badges,
            "connections": conn,
            "groups": groups_info,
        }


# =========================
# Discord Bot
# =========================
class Bot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        await self.tree.sync()

    async def on_ready(self):
        print(f"✅ BOT ONLINE COMO {self.user}")

bot = Bot()

@bot.tree.command(
    name="roblox",
    description="Analisa Roblox: badges + possíveis alts + grupos de segurança (se visíveis)."
)
@app_commands.describe(username="Username do Roblox")
async def roblox(interaction: discord.Interaction, username: str):
    await interaction.response.defer(thinking=True)

    try:
        data = analyze_account(username)

        # --- alts
        conn = data["connections"]
        counts = conn["counts"]
        suspects = conn["suspects"]

        def format_name(s: Dict[str, Any]) -> str:
            display = (s.get("display_name") or s.get("username") or "SemNome").strip()
            uname = (s.get("username") or "").strip()
            if uname and display and display.lower() != uname.lower():
                return f"{display} ({uname})"
            return display or uname or "SemNome"

        suspects_lines = "\n".join(
            f"• **{format_name(s)}** (ID {s['user_id']}) — {s['age_days']}d — **{s['score']}/100** "
            f"[{s['kinds']}] — simNome: {float(s.get('name_similarity') or 0.0):.2f}"
            f"{' — badges: ' + str(s['badges_total']) if s.get('badges_total') is not None else ''}"
            f"{' — (' + ', '.join(s['reasons']) + ')' if s.get('reasons') else ''}"
            for s in suspects
        ) or "• Nenhuma suspeita relevante (ou conexões privadas / rate limit)."

        # --- grupos
        ginfo = data["groups"]
        if ginfo.get("status") == "HIDDEN_OR_NONE":
            groups_block = f"• {ginfo.get('note')}"
            conflicts_block = "• (Sem análise de conflitos: não há grupos visíveis.)"
        else:
            security_groups = ginfo.get("security_groups", [])
            conflicts = ginfo.get("conflicts", [])

            groups_block = "\n".join(
                f"• {g['group_name']} — cargo: {g['role_name'] or '—'} (ID {g['group_id']})"
                for g in security_groups
            ) or "• Nenhum grupo de segurança detectado nos grupos visíveis."

            conflicts_block = "\n".join(
                f"• **{c['level']}** — {c['group_name']} "
                f"{('(ID ' + str(c['group_id']) + ')') if c.get('group_id') else ''} — {c['why']}"
                for c in conflicts
            ) or "• Nenhum conflito detectado pelo critério atual (nos grupos visíveis)."

        msg = (
            f"**Roblox:** {data['username']} (ID {data['user_id']})\n"
            f"**Idade da conta:** {data['age_days']} dias\n"
            f"**Badges:** {data['badges']}\n\n"
            f"**Conexões públicas (amostragem / dedup):**\n"
            f"• Friends: {counts.get('friends', 0)} | Followers: {counts.get('followers', 0)} | Followings: {counts.get('followings', 0)}\n"
            f"• Conexões únicas: {conn.get('dedup_total', 0)} | Deep-check badges: {conn.get('deep_badges_checked', 0)}\n\n"
            f"**Possíveis contas alternativas (top):**\n{suspects_lines}\n\n"
            f"**Grupos de segurança (militar/polícia/EB e similares) visíveis:**\n{groups_block}\n\n"
            f"**Possível conflito / “traição” (heurística, só em grupos visíveis):**\n{conflicts_block}\n\n"
            f"_Obs: análise usa apenas dados públicos; se estiver oculto, o bot só consegue indicar essa possibilidade._"
        )

        # ✅ envia em partes para não estourar 2000 chars
        await send_long_followup(interaction, msg)

    except Exception as e:
        await interaction.followup.send(f"❌ Erro: `{e}`")


# =========================
# START
# =========================
def main():
    token = load_token()
    print("[INFO] Token carregado:", token_fingerprint(token))
    bot.run(token)

if __name__ == "__main__":
    main()
