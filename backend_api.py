import os
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from google import genai
from google.genai import types

app = FastAPI(title="EduMate AI API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://edumateai.odoo.com"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

# These IDs match the model options in the EduMate AI website.
ALLOWED_MODELS = {
    "gemini-3.5-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-4-hydrogen",
}
DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=10000)


class ChatRequest(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=30)
    student_class: str = "Class 9"
    subject: str = "All Subjects"
    mode: str = "Standard"
    model: str = DEFAULT_MODEL


def make_system_prompt(student_class: str, subject: str, mode: str) -> str:
    mode_instructions = {
        "Standard": "Give balanced, clear explanations.",
        "Smart Reasoning": "Explain the reasoning in logical steps.",
        "Maths Genius": "For mathematics, show formulas and calculations step by step.",
        "Research": "Give a structured, detailed explanation with useful examples.",
    }
    if mode not in mode_instructions:
        mode = "Standard"

    return f"""
You are EduMate AI, a friendly and student-focused tutor.

Student level: {student_class}
Subject: {subject}
Learning mode: {mode}

Teaching instructions:
- Answer the student's actual question directly.
- Use simple language suitable for the selected class.
- Explain difficult ideas step by step.
- For maths, show formulas and calculations clearly.
- Use examples when they help understanding.
- Do not invent facts. If unsure, say so.
- Keep simple questions concise and detailed questions well explained.
- Use Markdown headings and bullet points when useful.
- Bold important keywords, definitions, formulas, and key takeaways.
- {mode_instructions[mode]}
"""


@app.get("/")
def home():
    return {"status": "online", "app": "EduMate AI"}


@app.post("/chat")
def chat(request: ChatRequest):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise HTTPException(status_code=500, detail="Gemini API key is not configured on the server.")

    model_name = request.model if request.model in ALLOWED_MODELS else DEFAULT_MODEL

    try:
        client = genai.Client(api_key=api_key)
        contents = []
        for message in request.messages:
            role = "model" if message.role == "assistant" else "user"
            contents.append(
                types.Content(
                    role=role,
                    parts=[types.Part.from_text(text=message.content)],
                )
            )

        response = client.models.generate_content(
            model=model_name,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=make_system_prompt(
                    request.student_class,
                    request.subject,
                    request.mode,
                ),
                temperature=0.7,
                max_output_tokens=1000,
            ),
        )

        answer = response.text
        if not answer:
            raise HTTPException(status_code=502, detail="Gemini returned an empty response.")
        return {"reply": answer, "model": model_name}

    except HTTPException:
        raise
    except Exception as exc:
        # Return the provider's error message so model/API problems can be diagnosed.
        raise HTTPException(
            status_code=502,
            detail=f"Gemini request failed for {model_name}: {str(exc)[:400]}",
        )
