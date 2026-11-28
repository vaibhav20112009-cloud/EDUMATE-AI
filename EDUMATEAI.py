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
from datetime import datetime

import streamlit as st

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

# -------------------------------------------------------------------
# PATHS AND CONSTANTS
# -------------------------------------------------------------------
APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(APP_DIR, "edumate_data")
IMAGE_DIR = os.path.join(DATA_DIR, "images")
HISTORY_FILE = os.path.join(DATA_DIR, "chats.json")
os.makedirs(IMAGE_DIR, exist_ok=True)

OLLAMA_FALLBACK_MODELS = ["llama3.2", "mistral", "deepseek-r1:7b", "phi3"]
GEMINI_MODELS = {
    "Gemini 2.5 Flash": "gemini-2.5-flash",
    "Gemini 2.0 Flash": "gemini-2.0-flash",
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
    .block-container {padding-top: 1.5rem; padding-bottom: 2rem;}
    .edu-title {font-size:2.25rem;font-weight:800;letter-spacing:-.5px;}
    .edu-subtitle {color:#9aa4b2;margin-top:-8px;margin-bottom:16px;}
    .edu-status {
        display:inline-block;padding:7px 12px;border-radius:10px;
        background:rgba(120,140,180,.12);
        border:1px solid rgba(150,160,190,.18);
        margin:4px 0 14px 0;font-size:.88rem;
    }
    div[data-testid="stChatMessage"] {border-radius:14px;}
    </style>
    """,
    unsafe_allow_html=True,
)
