from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel
import asyncio
import os
import tempfile
import edge_tts

app = FastAPI(title="Story Artist TTS API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

VOICES = {
    "tr-TR": "tr-TR-AhmetNeural",
    "ru-RU": "ru-RU-DmitryNeural",
    "vi-VN": "vi-VN-NamMinhNeural",
}

class TTSRequest(BaseModel):
    locale: str = "tr-TR"
    script: str

@app.post("/api/tts")
async def synthesize(req: TTSRequest):
    text = req.script.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Empty script")
    voice = VOICES.get(req.locale, "tr-TR-AhmetNeural")
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3")
    tmp.close()
    try:
        comm = edge_tts.Communicate(text, voice)
        await comm.save(tmp.name)
        with open(tmp.name, "rb") as f:
            data = f.read()
        return Response(content=data, media_type="audio/mpeg")
    finally:
        if os.path.exists(tmp.name):
            os.remove(tmp.name)
