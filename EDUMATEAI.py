# -*- coding: utf-8 -*-
"""
EduMate AI - stable Streamlit edition
Run with: python -m streamlit run EDUMATEAI.py
"""

import os
import re
import json
import time
import uuid
import html
import tempfile
import subprocess
from streamlit_autorefresh import st_autorefresh
from datetime import datetime, timedelta

import streamlit as st
from difflib import SequenceMatcher

try:
    from supabase import create_client
    SUPABASE_AVAILABLE = True
except Exception:
    create_client = None
    SUPABASE_AVAILABLE = False

try:
    import extra_streamlit_components as stx
    COOKIE_MANAGER_AVAILABLE = True
except Exception:
    stx = None
    COOKIE_MANAGER_AVAILABLE = False

# Optional integrations: the app still opens if these packages are missing.
try:
    import ollama
    OLLAMA_AVAILABLE = True
except Exception:
    ollama = None
    OLLAMA_AVAILABLE = False

try:
    from google import genai
    from google.genai import types as genai_types
    GEMINI_AVAILABLE = True
except Exception:
    genai = None
    genai_types = None
    GEMINI_AVAILABLE = False

try:
    from faster_whisper import WhisperModel
    WHISPER_AVAILABLE = True
except Exception:
    WhisperModel = None
    WHISPER_AVAILABLE = False


# -------------------------------------------------------------------
# PAGE CONFIG - must be the first Streamlit command
# -------------------------------------------------------------------
st.set_page_config(
    page_title="EduMate AI",
    page_icon="🎓",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Browser-persisted auth cookie (used only to restore the Supabase session).
_cookie_manager = stx.CookieManager(key="edumate_auth_cookie_manager") if COOKIE_MANAGER_AVAILABLE else None

# -------------------------------------------------------------------
# PATHS AND CONSTANTS
# -------------------------------------------------------------------
APP_DIR = os.path.dirname(os.path.abspath(__file__))
# Chat history is stored per account in Supabase; this local folder currently holds uploaded images.
DATA_DIR = os.path.join(APP_DIR, "edumate_data")
IMAGE_DIR = os.path.join(DATA_DIR, "images")
HISTORY_FILE = os.path.join(DATA_DIR, "chats.json")
os.makedirs(IMAGE_DIR, exist_ok=True)

OLLAMA_FALLBACK_MODELS = ["llama3.2", "mistral", "deepseek-r1:7b", "phi3"]
GEMINI_MODELS = {
    # First option is selected by default in Streamlit.
    "Gemini 3.5 Flash-Lite (Recommended)": "gemini-3.5-flash-lite",
    "Gemini 3.8 Flash": "gemini-3.8-flash",
    "Gemini 4 Hydrogen": "gemini-4-hydrogen",
    "Gemini 3.6 Flash": "gemini-3.6-flash",
}
CLASSES = [
    "Class 6", "Class 7", "Class 8", "Class 9", "Class 10",
    "Class 11", "Class 12", "Ungraded", "Pre-graduated",
]
SUBJECTS = [
    "All Subjects", "Mathematics", "Physics", "Chemistry", "Biology",
    "Computer Science", "Artificial Intelligence", "Robotics", "English",
    "Hindi", "History", "Geography", "Civics", "Economics",
    "General Knowledge", "Reasoning",
]
MODES = {
    "Standard": "Give balanced, clear explanations.",
    "Smart Reasoning": "Explain the reasoning in logical steps.",
    "Maths Genius": "For mathematics, show formulas and calculations step by step.",
    "Research": "Give a structured, detailed explanation with useful examples.",
}


# -------------------------------------------------------------------
# STYLING
# -------------------------------------------------------------------
st.markdown(
    """
    <style>
    #MainMenu, footer {visibility: hidden;}

    .block-container {
        padding-top: 1.5rem;
        padding-bottom: 5rem !important;
    }

    .edu-title {font-size:2.25rem;font-weight:800;letter-spacing:-.5px;}
    .edu-subtitle {color:#9aa4b2;margin-top:-8px;margin-bottom:16px;}
    .edu-status {
        display:inline-block;padding:7px 12px;border-radius:10px;
        background:rgba(120,140,180,.12);
        border:1px solid rgba(150,160,190,.18);
        margin:4px 0 14px 0;font-size:.88rem;
    }
    div[data-testid="stChatMessage"] {border-radius:14px;}

    /* Highlight important Markdown bold text in assistant replies. */
    div[data-testid="stChatMessage"] strong {
        background:rgba(255, 193, 7, .17);
        color:inherit;
        border-radius:4px;
        padding:1px 4px;
        font-weight:750;
        box-decoration-break:clone;
        -webkit-box-decoration-break:clone;
    }

    /* Style Streamlit's native bottom-anchored chat composer. */
    div[data-testid="stChatInput"] {
        border-radius:16px !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


# -------------------------------------------------------------------
# DATA HELPERS
# -------------------------------------------------------------------
def get_supabase_client():
    """Create one Supabase client per Streamlit session (never share auth state)."""
    if not SUPABASE_AVAILABLE:
        return None
    if "supabase_client" in st.session_state:
        return st.session_state.supabase_client

    try:
        config = st.secrets.get("supabase", {})
        supabase_url = (
            config.get("url", "")
            or st.secrets.get("SUPABASE_URL", "")
            or os.environ.get("SUPABASE_URL", "")
        )
        supabase_key = (
            config.get("anon_key", "")
            or st.secrets.get("SUPABASE_ANON_KEY", "")
            or os.environ.get("SUPABASE_ANON_KEY", "")
        )
    except Exception:
        supabase_url = os.environ.get("SUPABASE_URL", "")
        supabase_key = os.environ.get("SUPABASE_ANON_KEY", "")

    if not supabase_url or not supabase_key:
        return None

    try:
        client = create_client(str(supabase_url).strip(), str(supabase_key).strip())
        st.session_state.supabase_client = client
        return client
    except Exception as exc:
        st.error(f"Supabase connection could not be created: {exc}")
        return None


def clean_chat_data(data):
    """Validate chat JSON returned by Supabase before displaying it."""
    if not isinstance(data, dict):
        return {}
    cleaned = {}
    for chat_id, chat in data.items():
        if not isinstance(chat, dict):
            continue
        messages = chat.get("messages", [])
        if not isinstance(messages, list):
            messages = []
        cleaned[str(chat_id)] = {
            "id": str(chat.get("id", chat_id)),
            "title": str(chat.get("title", "New Chat")),
            "created_at": str(chat.get("created_at", "")),
            "updated_at": str(chat.get("updated_at", "")),
            "messages": [
                m for m in messages
                if isinstance(m, dict) and m.get("role") in ("user", "assistant")
            ],
        }
    return cleaned


def load_history():
    """Load only the signed-in user's chat history from Supabase."""
    client = get_supabase_client()
    user_id = st.session_state.get("user_id")
    if client is None or not user_id:
        return {}
    try:
        result = (
            client.table("edumate_user_data")
            .select("chats")
            .eq("user_id", user_id)
            .limit(1)
            .execute()
        )
        rows = result.data or []
        return clean_chat_data(rows[0].get("chats", {})) if rows else {}
    except Exception as exc:
        st.error(f"Could not load your saved chats from Supabase: {exc}")
        return {}


def save_history():
    """Save chat history to the signed-in user's own Supabase row."""
    client = get_supabase_client()
    user_id = st.session_state.get("user_id")
    if client is None or not user_id:
        return
    try:
        client.table("edumate_user_data").upsert(
            {
                "user_id": user_id,
                "chats": st.session_state.chats,
                "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            },
            on_conflict="user_id",
        ).execute()
    except Exception as exc:
        st.warning(f"Chat history could not be saved to your account: {exc}")






def persist_auth_session(session):
    if not COOKIE_MANAGER_AVAILABLE or not session:
        st.write("DEBUG: Cookie save result: False")
        return False

    try:
        payload = json.dumps({
            "access_token": session.access_token,
            "refresh_token": session.refresh_token,
        })

        _cookie_manager.set(
            "edumate_auth_session",
            payload,
            path="/",
            secure=True,
            same_site="lax",
        )

        st.write("DEBUG: Cookie save result: True")
        return True

    except Exception as exc:
        st.error(f"Cookie save error: {exc}")
        st.write("DEBUG: Cookie save result: False")
        return False


def restore_auth_session(client):
    if st.session_state.get("user_id"):
        return True

    if not COOKIE_MANAGER_AVAILABLE or client is None:
        return False

    try:
        cookies = _cookie_manager.get_all() or {}
        saved = cookies.get("edumate_auth_session")

        # Debug: cookie status only, never display tokens
        st.write("DEBUG: Auth cookie found:", bool(saved))
        st.write("DEBUG: Cookie names:", list(cookies.keys()))

        if not saved:
            check_count = st_autorefresh(
                interval=1000,
                limit=10,
                key="edumate_auth_cookie_wait",
            )

            if check_count < 10:
                st.info(
                    "Welcome back to EduMate AI! Restoring your account..."
                )
                st.stop()

            return False

        tokens = saved if isinstance(saved, dict) else json.loads(saved)

        access_token = tokens.get("access_token")
        refresh_token = tokens.get("refresh_token")

        if not access_token or not refresh_token:
            return False

        response = client.auth.set_session(
            access_token,
            refresh_token,
        )

        user = getattr(response, "user", None)
        session = getattr(response, "session", None)

        if not user and session:
            user = getattr(session, "user", None)

        if not user:
            return False

        st.session_state.user_id = str(user.id)
        st.session_state.user_email = user.email or ""

        if session:
            persist_auth_session(session)

        st.session_state.chats = load_history()

        return True

    except Exception as exc:
        st.warning(
            "Your saved session could not be restored. Please log in again."
        )
        st.write("DEBUG: Restore error:", str(exc))
        return False

def render_auth_gate():
    """Show Sign Up / Log In and stop until a user is authenticated."""
    if not SUPABASE_AVAILABLE:
        st.error("Supabase package is missing. Add `supabase` to requirements.txt and redeploy.")
        st.stop()

    client = get_supabase_client()
    if client is None:
        st.title("🎓 EduMate AI — Account Setup")
        st.warning("Supabase credentials are not configured yet.")
        st.markdown(
            "Streamlit Cloud → **Manage app → Settings → Secrets** mein ye add karo:"
        )
        st.code(
            '[supabase]\n'
            'url = "https://YOUR-PROJECT.supabase.co"\n'
            'anon_key = "YOUR-SUPABASE-ANON-KEY"',
            language="toml",
        )
        st.caption("Supabase ka service_role key yahan kabhi mat daalna.")
        st.stop()

    restore_auth_session(client)

    if st.session_state.get("user_id"):
        return

    st.title("🎓 Welcome to EduMate AI")
    st.caption("Create your own account or log in to access your personal chats.")

    login_tab, signup_tab = st.tabs(["Log In", "Sign Up"])

  
    with login_tab:
        with st.form("login_form"):
            login_email = st.text_input("Email")
            login_password = st.text_input("Password", type="password")
            login_submit = st.form_submit_button(
                "Login",
                use_container_width=True,
            )

        if login_submit:
            try:
                response = client.auth.sign_in_with_password({
                    "email": login_email,
                    "password": login_password,
                })

                st.write(
                    "DEBUG: User exists:",
                    response.user is not None,
                )
                st.write(
                    "DEBUG: Session exists:",
                    getattr(response, "session", None) is not None,
                )
                st.write(
                    "DEBUG: CookieManager available:",
                    COOKIE_MANAGER_AVAILABLE,
                )

                if response.user:
                    st.session_state.user_id = str(response.user.id)
                    st.session_state.user_email = (
                        response.user.email or login_email
                    )

                    cookie_result = persist_auth_session(
                        getattr(response, "session", None)
                    )

                    st.write(
                        "DEBUG: Cookie save result:",
                        cookie_result,
                    )

                    st.session_state.chats = load_history()

                    st.info("Finishing your login...")
                    st_autorefresh(
                        interval=1000,
                        limit=1,
                        key=f"edumate_login_save_{uuid.uuid4().hex}",
                    )
                    st.stop()

                else:
                    st.error("Login failed. Please check your credentials.")

            except Exception as exc:
                st.error(f"Login failed: {exc}")

    with signup_tab:
        with st.form("signup_form"):
            signup_email = st.text_input("Email", key="signup_email")
            signup_password = st.text_input(
                "Password",
                type="password",
                key="signup_password",
            )
            signup_submit = st.form_submit_button(
                "Create Account",
                use_container_width=True,
            )

        if signup_submit:
            try:
                response = client.auth.sign_up({
                    "email": signup_email,
                    "password": signup_password,
                })

                if response.user:
                    if getattr(response, "session", None):
                        st.session_state.user_id = str(response.user.id)
                        st.session_state.user_email = response.user.email or signup_email

                        persist_auth_session(response.session)
                        st.session_state.chats = load_history()

                        st.info("Finishing your signup...")
                        st_autorefresh(
                            interval=1000,
                            limit=1,
                            key=f"edumate_signup_save_{uuid.uuid4().hex}",
                        )
                        st.stop()
                    else:
                        st.success(
                            "Account created! Please verify your email, then log in."
                        )
                else:
                    st.error("Signup failed. Please try again.")

            except Exception as exc:
                st.error(f"Signup failed: {exc}")

    st.stop()


def create_chat():
    chat_id = str(uuid.uuid4())
    now = datetime.now().isoformat(timespec="seconds")

    st.session_state.chats[chat_id] = {
        "id": chat_id,
        "title": "New Chat",
        "title_manual": False,
        "created_at": now,
        "updated_at": now,
        "messages": [],
    }

    st.session_state.active_chat_id = chat_id
    st.session_state.messages = []

    st.query_params["chat"] = chat_id

    save_history()


def sync_active_chat():
    if not chat.get("title_manual", False):
        first_user_message = next(
            (
                str(message.get("content", "")).strip()
                for message in st.session_state.messages
                if message.get("role") == "user"
                and message.get("content")
            ),
            "",
        )

        if first_user_message:
            title = re.sub(r"\s+", " ", first_user_message).strip()
            chat["title"] = (
                title[:42] + ("..." if len(title) > 42 else "")
            )
        else:
            chat["title"] = "New Chat"

    chat["updated_at"] = datetime.now().isoformat(timespec="seconds")
    save_history()

def initialize_state():
    # One-time default migration: even an existing session previously set to
    # Offline Mode will open Online Mode once after this update. User changes
    # are preserved on later reruns.
    if not st.session_state.get("ai_version_default_applied", False):
        st.session_state.ai_version = "Online Mode"
        st.session_state.ai_version_default_applied = True

    if "chats" not in st.session_state:
        st.session_state.chats = load_history()
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "active_chat_id" not in st.session_state:
        st.session_state.active_chat_id = None
    if "selected_class" not in st.session_state:
        st.session_state.selected_class = "Class 9"
    if "selected_subject" not in st.session_state:
        st.session_state.selected_subject = "All Subjects"
    if "selected_mode" not in st.session_state:
        st.session_state.selected_mode = "Standard"
    if "selected_term" not in st.session_state:
        st.session_state.selected_term = None
    if "selected_term_explanation" not in st.session_state:
        st.session_state.selected_term_explanation = None

    
   
    # Initialize chat selection only once per Streamlit session.
    if not st.session_state.get("chat_state_initialized", False):

        requested_chat_id = st.query_params.get("chat")

        if requested_chat_id and requested_chat_id in st.session_state.chats:
            # Refresh or direct link: restore the requested chat.
            st.session_state.active_chat_id = requested_chat_id
            st.session_state.messages = list(
                st.session_state.chats[requested_chat_id].get("messages", [])
            )
        else:
            # Fresh homepage visit: create a new chat.
            create_chat()

        st.session_state.chat_state_initialized = True

# -------------------------------------------------------------------
# MODEL HELPERS
# -------------------------------------------------------------------
def get_ollama_models():
    """Ask the local Ollama service for models; never crash app startup."""
    if not OLLAMA_AVAILABLE:
        return []
    try:
        result = ollama.list()
        models = result.get("models", []) if isinstance(result, dict) else getattr(result, "models", [])
        names = []
        for item in models or []:
            if isinstance(item, dict):
                name = item.get("name") or item.get("model")
            else:
                name = getattr(item, "model", None) or getattr(item, "name", None)
            if name:
                names.append(str(name))
        return names
    except Exception:
        return []


def system_prompt():
    return f"""You are EduMate AI, a friendly and student-focused tutor.
Student level: {st.session_state.selected_class}
Subject: {st.session_state.selected_subject}
Learning mode: {st.session_state.selected_mode}

Teaching instructions:
- Answer the student's actual question directly.
- Use simple language suitable for the selected class.
- Explain difficult ideas step by step.
- For maths, show formulas and calculations clearly.
- Use examples when they help understanding.
- Do not invent facts. If unsure, say so.
- Keep simple questions concise and detailed questions well explained.
- Use Markdown headings and bullet points when they improve readability.
- Bold the most important keywords, definitions, formulas, and final takeaways with **Markdown bold**.
- Highlight only genuinely important words or short phrases; do not bold entire paragraphs.
- Use emojis occasionally and naturally only where they genuinely improve clarity or tone. Do not add an emoji to every line.
- If the user explicitly asks you to use emojis while chatting, use suitable emojis more actively throughout that conversation.
- If the user asks you to generate, draw, create, or show an image, do NOT claim to generate an actual image. Instead, create the clearest possible text-based outline/diagram using ASCII lines, boxes, arrows, and labels inside a fenced code block. Then add this exact sentence on a separate line at the end: "I sincerely apologize from the bottom of my heart, but I don't have an image generation feature."
- If the user asks for a labeled diagram or asks you to explain parts of something, make a text-based diagram with arrows pointing from each relevant part to its name. Keep labels readable and explain the parts below the diagram when useful.
- Never pretend that a text diagram is an actual generated image.
- {MODES[st.session_state.selected_mode]}
"""


def extract_highlighted_terms(answer, limit=12):
    """Return unique, short Markdown-bold phrases as clickable learning terms."""
    terms = re.findall(r"\*\*([^*\n]{2,60})\*\*", str(answer or ""))
    cleaned = []
    seen = set()
    for term in terms:
        term = re.sub(r"\s+", " ", term).strip(" .,:;!?")
        key = term.casefold()
        if term and key not in seen and len(term.split()) <= 6:
            seen.add(key)
            cleaned.append(term)
        if len(cleaned) >= limit:
            break
    return cleaned


def generate_term_explanation(term, ai_version, selected_model, gemini_label,
                              gemini_api_key, max_tokens, temperature):
    """Generate a short, class-appropriate explanation for a clicked keyword."""
    prompt = (
        f"Explain the term '{term}' to a {st.session_state.selected_class} student. "
        f"Subject context: {st.session_state.selected_subject}. "
        "Use simple language, give its meaning, one useful example, and why it matters. "
        "Keep the explanation focused on this term."
    )
    messages = [{"role": "user", "content": prompt}]
    if ai_version == "Offline Mode":
        if not selected_model:
            raise RuntimeError("Choose an Ollama model in the sidebar.")
        return "".join(ollama_response(messages, selected_model, 450, temperature))
    return "".join(gemini_response(
        messages, GEMINI_MODELS[gemini_label], gemini_api_key,
        min(max_tokens, 600), temperature
    ))


def _intent_similarity(user_text, examples):
    """Typo-tolerant phrase matching for short identity/developer questions."""
    words = re.findall(r"[a-z0-9]+", str(user_text).lower())
    # Expand common chat abbreviations before fuzzy matching.
    words = [{"u": "you", "r": "are", "ur": "your"}.get(word, word) for word in words]
    compact = "".join(words)
    if not compact:
        return 0.0
    best = 0.0
    for phrase in examples:
        target = re.sub(r"[^a-z0-9]", "", phrase.lower())
        best = max(best, SequenceMatcher(None, compact, target).ratio())

        # Also compare the closest-length substring, so an extra phrase
        # such as "in the world" does not defeat an otherwise clear intent.
        width = len(target)
        if len(compact) >= width:
            for offset in range(len(compact) - width + 1):
                best = max(
                    best,
                    SequenceMatcher(None, compact[offset:offset + width], target).ratio()
                )
    return best


def local_reply(user_text):
    cleaned = re.sub(r"[^a-z0-9 ]+", " ", str(user_text).lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    # Check developer questions first so "who made you?" is never
    # mistaken for the general "who are you?" identity question.
    developer_examples = [
        "who made you", "who created you", "who built you",
        "who developed you", "who is your developer",
        "who is your creator", "who made edumate",
        "who created edumate", "who developed edumate",
        "who is behind edumate",
    ]
    identity_examples = [
        "who are you", "who r you", "who r u", "who are u",
        "who in the world are you", "what are you",
        "tell me who you are", "your name",
    ]

    developer_score = _intent_similarity(cleaned, developer_examples)
    identity_score = _intent_similarity(cleaned, identity_examples)

    if developer_score >= 0.79 and developer_score >= identity_score:
        return "I am **EduMate AI**, developed by **Vaibhav Gupta**. 🎓"

    if identity_score >= 0.79:
        return "I’m **EduMate AI**, your student-friendly AI study assistant. 🎓"

    greetings = {
        "hi", "hii", "hello", "hey", "heya", "namaste",
        "good morning", "good afternoon", "good evening",
    }
    thanks = {"thanks", "thank you", "thank u", "thx", "shukriya", "dhanyavaad"}
    if cleaned in thanks:
        return "You are welcome! 😊 Aur kisi topic mein help chahiye toh poochho."
    if cleaned in greetings:
        return "Hello! 😊 Main EduMate AI hoon. Batao, aaj kya seekhna hai?"
    if cleaned in {"how are you", "how r you", "how r u", "kaise ho", "kaisa hai"}:
        return "I’m ready to help! 😊 What would you like to learn today?"
    return None


def ollama_response(messages, model_name, max_tokens, temperature):
    if not OLLAMA_AVAILABLE:
        raise RuntimeError("Ollama Python package missing. Install it using: python -m pip install ollama")
    chat_messages = [{"role": "system", "content": system_prompt()}]
    for item in messages:
        role = item.get("role")
        content = item.get("content", "")
        if role in ("user", "assistant") and content:
            chat_messages.append({"role": role, "content": content})
    stream = ollama.chat(
        model=model_name,
        messages=chat_messages,
        options={"num_predict": max_tokens, "temperature": temperature},
        stream=True,
    )
    for part in stream:
        piece = (part.get("message") or {}).get("content", "")
        if piece:
            yield piece


def gemini_response(messages, model_id, api_key, max_tokens, temperature):
    """Generate a Gemini response using SDK-native Content and Part objects."""
    if not GEMINI_AVAILABLE:
        raise RuntimeError(
            "Gemini SDK missing. Install it using: python -m pip install -U google-genai"
        )

    api_key = (api_key or "").strip()
    if not api_key:
        raise RuntimeError(
            "Gemini API key nahi mili. Streamlit Secrets mein GEMINI_API_KEY set karo."
        )

    client = genai.Client(api_key=api_key)
    contents = []

    for item in messages:
        message_role = item.get("role")
        if message_role not in ("user", "assistant"):
            continue

        role = "model" if message_role == "assistant" else "user"
        parts = []
        content = str(item.get("content", "") or "")
        if content:
            parts.append(genai_types.Part.from_text(text=content))

        image_path = item.get("image_path")
        if role == "user" and image_path and os.path.isfile(image_path):
            with open(image_path, "rb") as image_handle:
                image_bytes = image_handle.read()
            extension = os.path.splitext(image_path)[1].lower()
            mime_type = (
                "image/png" if extension == ".png"
                else "image/webp" if extension == ".webp"
                else "image/jpeg"
            )
            parts.append(
                genai_types.Part.from_bytes(data=image_bytes, mime_type=mime_type)
            )

        if parts:
            contents.append(genai_types.Content(role=role, parts=parts))

    if not contents:
        raise RuntimeError("Chat history is empty. Please send your question again.")

    config = genai_types.GenerateContentConfig(
        system_instruction=system_prompt(),
        temperature=temperature,
        max_output_tokens=max_tokens,
    )
    for chunk in client.models.generate_content_stream(
        model=model_id,
        contents=contents,
        config=config,
    ):
        piece = getattr(chunk, "text", None)
        if piece:
            yield piece


@st.cache_resource(show_spinner=False)
def get_whisper_model():
    if not WHISPER_AVAILABLE:
        return None
    # Download/cache the model through faster-whisper. A compatible
    # huggingface_hub + fsspec pair is required in requirements.txt.
    return WhisperModel("base", device="cpu", compute_type="int8")


def transcribe_recording(audio_upload):
    if not WHISPER_AVAILABLE:
        raise RuntimeError(
            "Offline voice transcription is not installed. Run: "
            "python -m pip install faster-whisper"
        )
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav") as temp:
            temp.write(audio_upload.getvalue())
            temp_path = temp.name
        model = get_whisper_model()
        segments, _ = model.transcribe(temp_path, vad_filter=True)
        text = " ".join(segment.text.strip() for segment in segments).strip()
        if not text:
            raise RuntimeError("No speech was detected. Please record again.")
        return text
    finally:
        if temp_path and os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


# -------------------------------------------------------------------
# COPY / TEXT-TO-SPEECH CONTROLS
# -------------------------------------------------------------------
def typewriter_stream(text, chunk_size=3):
    """Yield small text chunks so short local replies also appear with a typing effect."""
    text = str(text or "")
    for index in range(0, len(text), chunk_size):
        yield text[index:index + chunk_size]


def show_response_controls(answer):
    safe_answer = json.dumps(answer, ensure_ascii=False)
    page = f"""
    <html><body style="margin:0;background:transparent;font-family:Arial,sans-serif;">
      <div style="display:flex;gap:8px;align-items:center;min-height:40px;flex-wrap:wrap;">
        <button id="copy" style="padding:7px 12px;border-radius:8px;border:1px solid #64748b;background:#172033;color:white;cursor:pointer;">📋 Copy</button>
        <button id="listen" style="padding:7px 12px;border-radius:8px;border:1px solid #64748b;background:#172033;color:white;cursor:pointer;">🔊 Listen</button>
        <button id="stop" style="padding:7px 12px;border-radius:8px;border:1px solid #64748b;background:#172033;color:white;cursor:pointer;">⏹ Stop</button>
        <span id="status" style="font-size:12px;color:#9aa4b2;"></span>
      </div>
      <script>
        const answer = {safe_answer};
        const status = document.getElementById("status");
        document.getElementById("copy").onclick = async () => {{
          try {{
            if (navigator.clipboard && window.isSecureContext) {{
              await navigator.clipboard.writeText(answer);
            }} else {{
              const box = document.createElement("textarea");
              box.value = answer;
              document.body.appendChild(box);
              box.select();
              document.execCommand("copy");
              box.remove();
            }}
            status.textContent = "Copied";
          }} catch (error) {{
            status.textContent = "Copy was blocked by browser";
          }}
        }};
        document.getElementById("listen").onclick = () => {{
          if (!("speechSynthesis" in window)) {{
            status.textContent = "Text-to-speech is not supported";
            return;
          }}
          window.speechSynthesis.cancel();
          const utterance = new SpeechSynthesisUtterance(answer);
          utterance.rate = 0.95;
          utterance.onstart = () => status.textContent = "Speaking...";
          utterance.onend = () => status.textContent = "Finished";
          utterance.onerror = () => status.textContent = "Playback error";
          window.speechSynthesis.speak(utterance);
        }};
        document.getElementById("stop").onclick = () => {{
          if ("speechSynthesis" in window) window.speechSynthesis.cancel();
          status.textContent = "Stopped";
        }};
      </script>
    </body></html>
    """
    st.components.v1.html(page, height=46, scrolling=False)


# -------------------------------------------------------------------
# ACCOUNT AUTHENTICATION
# -------------------------------------------------------------------
render_auth_gate()

# -------------------------------------------------------------------
# INITIALIZE APP
# -------------------------------------------------------------------
initialize_state()

# -------------------------------------------------------------------
# SIDEBAR
# -------------------------------------------------------------------
with st.sidebar:
    st.markdown("## 🎓 EduMate AI")
    st.caption("Your student-friendly study assistant")
    st.caption(f"👤 {html.escape(st.session_state.get('user_email', 'Signed-in user'))}")

    if st.button("Log Out", use_container_width=True, key="edumate_logout"):
        try:
            get_supabase_client().auth.sign_out()
        except Exception:
            pass

        if COOKIE_MANAGER_AVAILABLE:
            try:
                _cookie_manager.delete("edumate_auth_session")
            except Exception:
                pass

        for state_key in (
            "user_id", "user_email", "chats", "messages", "active_chat_id",
            "selected_term", "selected_term_explanation", "supabase_client",
            "chat_state_initialized", "ai_version_default_applied"
        ):
            st.session_state.pop(state_key, None)

        st.query_params.clear()
        st.rerun()

    st.divider()
    st.subheader("🌐 AI Version")
    ai_version = st.radio(
        "Choose how EduMate AI should answer",
        ["Offline Mode", "Online Mode"],
        key="ai_version",
    )

    selected_model = None
    gemini_label = None
    gemini_api_key = ""

    if ai_version == "Offline Mode":
        st.markdown("**🖥️ Offline Mode — Ollama**")
        detected_models = get_ollama_models()
        model_options = detected_models if detected_models else OLLAMA_FALLBACK_MODELS
        if not OLLAMA_AVAILABLE:
            st.warning(
                "Ollama's Python package is missing in this environment. "
                "Install it with: python -m pip install ollama"
            )
        elif not detected_models:
            if os.path.isdir("/mount/src"):
                st.info(
                    "Ollama Offline Mode works when EduMate AI is running on your laptop "
                    "with Ollama installed and running. This Streamlit Cloud app cannot "
                    "connect to Ollama models stored on your laptop. Gemini Online Mode "
                    "continues to work on Streamlit Cloud."
                )
            else:
                st.info(
                    "Ollama is installed, but no local models were detected. "
                    "Please start the Ollama app and check your installed models."
                )
        selected_model = st.selectbox("Select Ollama model", model_options)
    else:
        st.markdown("**☁️ Online Mode — Gemini**")
        gemini_label = st.selectbox("Select Gemini model", list(GEMINI_MODELS.keys()))
        # Prefer Streamlit Secrets (persistent across app restarts/deployments).
        # Environment variable is supported for local/server deployments too.
        try:
            saved_gemini_key = st.secrets.get("GEMINI_API_KEY", "")
        except Exception:
            saved_gemini_key = ""
        saved_gemini_key = saved_gemini_key or os.environ.get("GEMINI_API_KEY", "")

        if saved_gemini_key:
            gemini_api_key = str(saved_gemini_key).strip()
            st.success("Gemini API key loaded from saved configuration.")
        else:
            st.warning(
                "Gemini API key saved configuration mein nahi mili. "
                "Streamlit Secrets mein GEMINI_API_KEY add karo."
            )
            gemini_api_key = st.text_input(
                "Gemini API key (temporary for this session)",
                type="password",
                help="Permanent setup: Streamlit app → Settings → Secrets → GEMINI_API_KEY.",
            )

        if not GEMINI_AVAILABLE:
            st.warning("Install Gemini support: python -m pip install -U google-genai")

    st.divider()
    class_index = CLASSES.index(st.session_state.selected_class)
    st.session_state.selected_class = st.selectbox(
        "📚 Choose your level", CLASSES, index=class_index
    )
    subject_index = SUBJECTS.index(st.session_state.selected_subject)
    st.session_state.selected_subject = st.selectbox(
        "📖 Choose subject", SUBJECTS, index=subject_index
    )

    st.divider()
    max_tokens = st.slider("Max response length", 100, 2000, 700, step=50)
    temperature = st.slider("Creativity", 0.1, 1.0, 0.7, step=0.1)

    st.divider()
    st.subheader("🧠 Learning Mode")
    mode_names = list(MODES.keys())
    st.session_state.selected_mode = st.radio(
        "Choose a mode",
        mode_names,
        index=mode_names.index(st.session_state.selected_mode),
    )
    st.caption(MODES[st.session_state.selected_mode])

    st.divider()
    st.subheader("💾 Chat History")
    if st.button("➕ New Chat", use_container_width=True):
        create_chat()
        st.rerun()

    sorted_chats = sorted(
        st.session_state.chats.values(),
        key=lambda chat: str(chat.get("updated_at", "")),
        reverse=True,
    )
    for chat in sorted_chats:
        chat_id = chat.get("id")
        title = chat.get("title", "New Chat")

        chat_col, menu_col = st.columns([5, 1])

        with chat_col:
            prefix = (
                "🟢 " if chat_id == st.session_state.active_chat_id
                else "💬 "
            )

            if st.button(
                prefix + title,
                key=f"open_chat_{chat_id}",
                use_container_width=True
            ):
                st.session_state.active_chat_id = chat_id
                st.session_state.messages = list(
                    chat.get("messages", [])
                )
                st.query_params["chat"] = chat_id
                st.rerun()

        with menu_col:
            with st.popover("⋮", use_container_width=True):

                st.markdown("**Chat options**")

                new_title = st.text_input(
                    "Chat name",
                    value=title,
                    key=f"rename_input_{chat_id}"
                )

                if st.button(
                    "✏️ Rename",
                    key=f"rename_save_{chat_id}",
                    use_container_width=True
                ):
                    new_title = new_title.strip()

                    if new_title:
                        st.session_state.chats[chat_id]["title"] = new_title
                        st.session_state.chats[chat_id]["title_manual"] = True

                        save_history()
                        st.rerun()
                    else:
                        st.warning("Enter a chat name.")

                st.divider()

                confirm_delete = st.checkbox(
                    "Confirm deletion",
                    key=f"confirm_delete_{chat_id}"
                )

                if st.button(
                    "🗑️ Delete chat",
                    key=f"delete_chat_{chat_id}",
                    type="primary",
                    disabled=not confirm_delete,
                    use_container_width=True
                ):
                    st.session_state.chats.pop(chat_id, None)

                    if st.session_state.active_chat_id == chat_id:
                        st.session_state.active_chat_id = None
                        st.session_state.messages = []

                    save_history()

                    if not st.session_state.chats:
                        create_chat()

                    st.rerun()

    if st.button("🗑️ Clear Current Chat", use_container_width=True):
        st.session_state.messages = []
        if st.session_state.active_chat_id in st.session_state.chats:
            st.session_state.chats[st.session_state.active_chat_id]["messages"] = []
            st.session_state.chats[st.session_state.active_chat_id]["title"] = "New Chat"
        save_history()
        st.rerun()

    st.divider()
    st.subheader("📘 Explore a highlighted term")
    selected_term = st.session_state.get("selected_term")
    if selected_term:
        st.markdown(f"**Selected:** {html.escape(selected_term)}")
        if st.session_state.get("selected_term_explanation") is None:
            try:
                with st.spinner(f"Explaining {selected_term}..."):
                    st.session_state.selected_term_explanation = generate_term_explanation(
                        selected_term, ai_version, selected_model, gemini_label,
                        gemini_api_key, max_tokens, temperature
                    )
            except Exception as exc:
                st.session_state.selected_term_explanation = (
                    f"Sorry, I couldn't explain this term right now: {exc}"
                )
        st.info(st.session_state.selected_term_explanation)
        if st.button("Close explanation", key="close_term_explanation", use_container_width=True):
            st.session_state.selected_term = None
            st.session_state.selected_term_explanation = None
            st.rerun()
    else:
        st.caption("Click a highlighted keyword below an EduMate AI answer to explore it here.")

    st.divider()
    st.caption("Developed by Vaibhav Gupta")


# -------------------------------------------------------------------
# MAIN UI
# -------------------------------------------------------------------
st.markdown('<div class="edu-title">🤖 EduMate AI</div>', unsafe_allow_html=True)
st.markdown(
    '<div class="edu-subtitle">Your AI study companion — ask questions, solve problems and learn smarter.</div>',
    unsafe_allow_html=True,
)
st.markdown(
    '<div class="edu-status">'
    + html.escape(st.session_state.selected_class)
    + " &nbsp; • &nbsp; "
    + html.escape(st.session_state.selected_subject)
    + " &nbsp; • &nbsp; "
    + html.escape(st.session_state.selected_mode)
    + "</div>",
    unsafe_allow_html=True,
)

st.subheader("⚡ Choose Your Learning Mode")
mode_columns = st.columns(4)
for column, (mode_name, _) in zip(mode_columns, MODES.items()):
    with column:
        if st.button(mode_name, use_container_width=True, key=f"mode_{mode_name}"):
            st.session_state.selected_mode = mode_name
            st.rerun()

st.divider()

# Display existing conversation
for message_index, message in enumerate(st.session_state.messages):
    role = message.get("role", "assistant")
    with st.chat_message(role, avatar="😎" if role == "assistant" else None):
        image_path = message.get("image_path")
        if image_path and os.path.isfile(image_path):
            st.image(image_path, caption="Uploaded image", use_container_width=True)
        message_content = message.get("content", "")
        st.markdown(message_content)
        if role == "assistant":
            # Streamlit buttons provide reliable click handling. These keyword
            # chips sit directly below the answer and open the sidebar explainer.
            highlighted_terms = extract_highlighted_terms(message_content)
            if highlighted_terms:
                st.caption("🔎 Explore highlighted terms:")
                term_columns = st.columns(min(4, len(highlighted_terms)))
                for term_index, term in enumerate(highlighted_terms):
                    with term_columns[term_index % len(term_columns)]:
                        if st.button(
                            f"📘 {term}",
                            key=f"term_{message_index}_{term_index}_{uuid.uuid5(uuid.NAMESPACE_DNS, term).hex[:8]}",
                            use_container_width=True,
                        ):
                            st.session_state.selected_term = term
                            st.session_state.selected_term_explanation = None
                            st.rerun()
            elapsed = message.get("elapsed_seconds")
            if elapsed is not None:
                st.caption(f"⏱️ Response time: {float(elapsed):.2f} seconds")
            show_response_controls(message_content)


# -------------------------------------------------------------------
# -------------------------------------------------------------------
# USER INPUT
# -------------------------------------------------------------------
# Native Streamlit chat_input stays attached to the bottom of the viewport
# while the conversation above it scrolls.
audio_input_fn = getattr(st, "audio_input", None)
audio_file = None
audio_send = False

# Keep voice recording available as a separate compact control.
if audio_input_fn is not None:
    audio_col, audio_send_col = st.columns([4, 1])
    with audio_col:
        audio_file = audio_input_fn("🎙️ Record your question", sample_rate=16000)
    with audio_send_col:
        st.markdown("<div style='height:1.8rem'></div>", unsafe_allow_html=True)
        audio_send = st.button("Send voice", use_container_width=True)
else:
    st.caption("Voice recording is unavailable in this Streamlit version.")

chat_submission = st.chat_input(
    "Message EduMate AI...",
    accept_file="multiple",
    file_type=["png", "jpg", "jpeg", "webp"],
)

send = chat_submission is not None or audio_send
user_text = chat_submission.text if chat_submission is not None else ""
image_file = None
if chat_submission is not None:
    uploaded_files = list(chat_submission.files or [])
    if uploaded_files:
        image_file = uploaded_files[0]

# PROCESS SUBMISSION
# -------------------------------------------------------------------
if send:
    prompt = (user_text or "").strip()

    if audio_file is not None and not prompt:
        try:
            with st.spinner("🎙️ Transcribing your recording..."):
                prompt = transcribe_recording(audio_file)

        except Exception as exc:
            st.error(f"Voice transcription failed: {exc}")
            st.exception(exc)
            st.stop()

    if not prompt and image_file is None:
        st.warning("Please type a question, record your voice, or upload an image.")
        st.stop()

    if not prompt:
        prompt = "Please describe and explain the uploaded image."

    saved_image_path = None
    if image_file is not None:
        try:
            extension = os.path.splitext(image_file.name)[1].lower()
            if extension not in (".png", ".jpg", ".jpeg", ".webp"):
                extension = ".png"
            saved_image_path = os.path.join(IMAGE_DIR, uuid.uuid4().hex + extension)
            with open(saved_image_path, "wb") as image_handle:
                image_handle.write(image_file.getvalue())
        except Exception as exc:
            st.error(f"Could not save uploaded image: {exc}")
            st.stop()

    local_answer = local_reply(prompt)
    user_message = {"role": "user", "content": prompt}
    if saved_image_path:
        user_message["image_path"] = saved_image_path
    st.session_state.messages.append(user_message)

    start_time = time.perf_counter()
    try:
        with st.spinner("😎 🫡 🤔 EduMate AI is thinking..."):
            with st.chat_message("assistant", avatar="😎"):
                if local_answer is not None:
                    answer_text = st.write_stream(typewriter_stream(local_answer))
                elif ai_version == "Offline Mode":
                    if not selected_model:
                        raise RuntimeError("Choose an Ollama model in the sidebar.")
                    if saved_image_path:
                        raise RuntimeError(
                            "Image questions need a vision-capable Ollama model. "
                            "Use Online Mode for image questions, or install a vision model such as llava."
                        )
                    answer_text = st.write_stream(
                        ollama_response(
                            st.session_state.messages,
                            selected_model,
                            max_tokens,
                            temperature,
                        )
                    )
                else:
                    answer_text = st.write_stream(
                        gemini_response(
                            st.session_state.messages,
                            GEMINI_MODELS[gemini_label],
                            gemini_api_key,
                            max_tokens,
                            temperature,
                        )
                    )

                elapsed = time.perf_counter() - start_time
                st.caption(f"⏱️ Response time: {elapsed:.2f} seconds")
                show_response_controls(answer_text or "")

        if not answer_text:
            raise RuntimeError("The selected AI model returned an empty response.")

        st.session_state.messages.append(
            {
                "role": "assistant",
                "content": answer_text,
                "elapsed_seconds": elapsed,
            }
        )


        # Scroll the actual Streamlit chat viewport to the newest message.
        # Keep watching briefly so each streamed text update stays in view.
        st.components.v1.html(
            """
            <script>
            (() => {
              try {
                const w = window.parent;
                const d = w.document;

                const findScrollTarget = () => {
                  const candidates = [
                    d.querySelector('[data-testid="stMain"]'),
                    d.querySelector('[data-testid="stAppViewContainer"]'),
                    d.querySelector('section.main')
                  ].filter(Boolean);

                  for (const candidate of candidates) {
                    let node = candidate;
                    while (node && node !== d.body) {
                      const style = w.getComputedStyle(node);
                      const canScroll = /(auto|scroll)/.test(style.overflowY) &&
                                        node.scrollHeight > node.clientHeight + 2;
                      if (canScroll) return node;
                      node = node.parentElement;
                    }
                  }
                  return d.scrollingElement || d.documentElement;
                };

                const scrollToLatest = () => {
                  const target = findScrollTarget();
                  target.scrollTo({ top: target.scrollHeight, behavior: 'auto' });
                  const messages = d.querySelectorAll('[data-testid="stChatMessage"]');
                  if (messages.length) {
                    messages[messages.length - 1].scrollIntoView({
                      block: 'end',
                      behavior: 'auto'
                    });
                  }
                };

                let attempts = 0;
                const repeatScroll = () => {
                  scrollToLatest();
                  attempts += 1;
                  if (attempts < 12) w.requestAnimationFrame(repeatScroll);
                };
                repeatScroll();

                const main = d.querySelector('[data-testid="stMain"]') ||
                             d.querySelector('[data-testid="stAppViewContainer"]') ||
                             d.body;
                const observer = new w.MutationObserver(scrollToLatest);
                observer.observe(main, {
                  subtree: true,
                  childList: true,
                  characterData: true
                });
                w.setTimeout(() => observer.disconnect(), 120000);
              } catch (error) {
                // Do not interrupt chat if the host browser restricts frame access.
              }
            })();
            </script>
            """,
            height=0,
            scrolling=False,
        )
        sync_active_chat()
        st.rerun()

    except Exception as exc:
        elapsed = time.perf_counter() - start_time
        st.error(f"EduMate AI could not complete the response: {exc}")
        sync_active_chat()

st.divider()
st.caption(
    f"EduMate AI • {st.session_state.selected_class} • "
    f"{st.session_state.selected_subject} • {st.session_state.selected_mode}"
)
