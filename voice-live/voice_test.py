import asyncio
import os

import sounddevice as sd
from dotenv import load_dotenv
from google import genai
from google.genai import types

load_dotenv()

API_KEY = os.getenv("GEMINI_API_KEY")

if not API_KEY:
    raise RuntimeError("GEMINI_API_KEY missing from .env")

MODEL = "gemini-3.1-flash-live-preview"

INPUT_RATE = 16000
OUTPUT_RATE = 24000
CHANNELS = 1
BLOCK_SIZE = 1024


class AtlasVoice:
    def __init__(self):
        self.session = None
        self.loop = None

        self.mic_queue = asyncio.Queue(maxsize=20)
        self.speaker_queue = asyncio.Queue(maxsize=100)

    def mic_callback(self, indata, frames, time_info, status):
        if status:
            print("MIC:", status)

        audio = bytes(indata)

        if self.loop:
            self.loop.call_soon_threadsafe(
                self.put_mic_audio,
                audio
            )

    def put_mic_audio(self, audio):
        if not self.mic_queue.full():
            self.mic_queue.put_nowait(audio)

    async def microphone_loop(self):
        with sd.RawInputStream(
            samplerate=INPUT_RATE,
            blocksize=BLOCK_SIZE,
            channels=CHANNELS,
            dtype="int16",
            callback=self.mic_callback
        ):
            print("Microphone ready.")

            while True:
                audio = await self.mic_queue.get()

                await self.session.send_realtime_input(
                    audio=types.Blob(
                        data=audio,
                        mime_type="audio/pcm;rate=16000"
                    )
                )

    async def speaker_loop(self):
        with sd.RawOutputStream(
            samplerate=OUTPUT_RATE,
            channels=CHANNELS,
            dtype="int16"
        ) as output:
            print("Speaker ready.")

            while True:
                audio = await self.speaker_queue.get()

                await asyncio.to_thread(
                    output.write,
                    audio
                )

    def clear_speaker(self):
        while not self.speaker_queue.empty():
            try:
                self.speaker_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def receive_one_turn(self):
        async for response in self.session.receive():

            if response.server_content:
                content = response.server_content

                if content.model_turn:
                    for part in content.model_turn.parts:
                        if part.inline_data and part.inline_data.data:
                            await self.speaker_queue.put(
                                part.inline_data.data
                            )

                if content.input_transcription:
                    text = content.input_transcription.text
                    if text:
                        print("\nYOU:", text)

                if content.output_transcription:
                    text = content.output_transcription.text
                    if text:
                        print("\nATLAS:", text)

                if content.interrupted:
                    self.clear_speaker()
                    print("\n[Interrupted]")

    async def receive_loop(self):
        while True:
            await self.receive_one_turn()

    async def run(self):
        self.loop = asyncio.get_running_loop()

        client = genai.Client(api_key=API_KEY)

        config = types.LiveConnectConfig(
            response_modalities=[
                types.Modality.AUDIO
            ],

            system_instruction=(
                "You are Atlas, a fast natural desktop voice assistant. "
                "Keep replies concise. "
                "If the user speaks Hindi or Hinglish, reply naturally "
                "in the same style."
            ),

            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=
                    types.PrebuiltVoiceConfig(
                        voice_name="Kore"
                    )
                )
            ),

            input_audio_transcription=
            types.AudioTranscriptionConfig(),

            output_audio_transcription=
            types.AudioTranscriptionConfig(),
        )

        print()
        print("==============================")
        print("       ATLAS LIVE VOICE")
        print("==============================")
        print("Connecting...")

        async with client.aio.live.connect(
            model=MODEL,
            config=config
        ) as session:

            self.session = session

            print("CONNECTED")
            print("Start talking.")
            print("Press Ctrl+C to stop.")
            print()

            async with asyncio.TaskGroup() as tg:
                tg.create_task(self.microphone_loop())
                tg.create_task(self.speaker_loop())
                tg.create_task(self.receive_loop())


if __name__ == "__main__":
    try:
        asyncio.run(AtlasVoice().run())
    except KeyboardInterrupt:
        print("\nAtlas Voice stopped.")