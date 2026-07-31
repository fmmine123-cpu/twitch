import os
import asyncio
import subprocess
import time
import re
import base64
import signal
from collections import deque
from datetime import datetime
from dotenv import load_dotenv
from twitchio.ext import commands
from openai import AsyncOpenAI
import speech_recognition as sr
from shazamio import Shazam

load_dotenv()

# Определяем путь к ffmpeg
CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
FFMPEG_PATH = os.path.join(CURRENT_DIR, 'ffmpeg')

if not os.path.exists(FFMPEG_PATH):
    import shutil
    ffmpeg_system = shutil.which('ffmpeg')
    if ffmpeg_system:
        FFMPEG_PATH = ffmpeg_system
    else:
        print("⚠️ FFMPEG не найден!")

class DeepSeekBot(commands.Bot):
    def __init__(self):
        super().__init__(
            token=os.environ.get('TWITCH_BOT_TOKEN'),
            prefix='!',
            initial_channels=[os.environ.get('TWITCH_CHANNEL', 'devmaks_mc')]
        )
        
        self.ai_client = AsyncOpenAI(
            api_key=os.environ.get('OPENROUTER_API_KEY'),
            base_url=os.environ.get('OPENROUTER_BASE_URL', 'https://openrouter.ai/api/v1')
        )
        
        self.model = os.environ.get('DEEPSEEK_MODEL', 'deepseek/deepseek-chat')
        self.vision_model = os.environ.get('VISION_MODEL', 'openrouter/free')
        self.channel_name = os.environ.get('TWITCH_CHANNEL', 'devmaks_mc')
        
        self.shazam = Shazam()
        
        self.current_mode = 'aggressive'
        self.recording_active = False
        self.vision_active = False
        self.listener_task = None
        
        self.recognizer = sr.Recognizer()
        
        self.chat_history = deque(maxlen=50)
        self.active_users = deque(maxlen=100)
        self.command_count = 0
        self.user_requests = {}
        self.last_vision_context = ""
        
        self.last_song = None
        self.last_song_time = 0
        self.is_identifying = False
        
        self.sara_mode = True
        self.sara_triggered = False
        self.stream_url_cache = None
        self.stream_url_cache_time = 0
        
        self.last_bot_message = ""
        self.last_bot_message_time = 0
        self.bot_username = os.environ.get('TWITCH_BOT_NICK', 'dalvvbot').lower()
        
        self.dialog_mode = False
        self.dialog_user = None
        self.dialog_timeout = 30
        self.dialog_start_time = 0
        self.dialog_history = []

        print(f"🤖 Бот запущен! Канал: {self.channel_name}")
        print(f"🎭 Режим: {self.current_mode}")
        print(f"🎙️ Прослушивание стрима: ВЫКЛЮЧЕНО")
        print(f"👁️ Видение стрима: ВЫКЛЮЧЕНО")
        print(f"👩 Режим 'Сара': ВКЛЮЧЕН")
        print(f"🤖 Имя бота: {self.bot_username}")
        print(f"🎵 Распознавание музыки: ПО КОМАНДЕ !song (ShazamIO)")
        print(f"📁 FFmpeg путь: {FFMPEG_PATH}")

    async def event_ready(self):
        print(f"✅ Бот {self.nick} готов к работе!")
        if self.connected_channels:
            print(f"📺 Подключен к: {', '.join([c.name for c in self.connected_channels])}")
        print("💡 Команды: !rec on - включить прослушивание, !song - распознать песню")

    async def event_message(self, message):
        if message.author is None:
            return
        if message.author.name.lower() == self.nick.lower():
            return
        
        self.chat_history.append({
            'user': message.author.name,
            'message': message.content,
            'time': datetime.now().isoformat()
        })
        if message.author.name not in self.active_users:
            self.active_users.append(message.author.name)
        
        await self.handle_commands(message)

    def check_bot_mentioned(self, text):
        if not text:
            return False
        
        text_lower = text.lower()
        
        if not self.sara_mode:
            return True
        
        keywords = ['сара', 'сару', 'саре', 'сарой', 'сар', 'зара', 'зару', 'заре']
        for keyword in keywords:
            if keyword in text_lower:
                return True
        
        words = re.findall(r'\b\w+\b', text_lower)
        for word in words:
            if len(word) < 2:
                continue
            if word.startswith(('сар', 'зар')):
                return True
            if 'сар' in word or 'зар' in word:
                return True
        
        return False

    async def get_stream_url(self):
        try:
            current_time = time.time()
            if self.stream_url_cache and (current_time - self.stream_url_cache_time) < 30:
                return self.stream_url_cache
            
            cmd = ["streamlink", f"twitch.tv/{self.channel_name}", "720p", "--stream-url"]
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            stream_url = result.stdout.strip()
            
            if stream_url and 'http' in stream_url:
                self.stream_url_cache = stream_url
                self.stream_url_cache_time = current_time
                return stream_url
            return None
        except Exception as e:
            print(f"❌ Ошибка получения URL: {e}")
            return None

    async def capture_audio_async(self, duration=15, output_file="temp_audio.mp3"):
        """Асинхронный захват аудио через streamlink"""
        try:
            print(f"🎵 Захватываю аудио через streamlink ({duration} сек)...")
            
            # Запускаем процесс streamlink
            cmd = [
                "streamlink",
                f"twitch.tv/{self.channel_name}",
                "audio_only",
                "--output", output_file,
                "--force"
            ]
            
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            
            # Ждем duration секунд
            await asyncio.sleep(duration)
            
            # Отправляем сигнал завершения
            process.terminate()
            
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except asyncio.TimeoutError:
                process.kill()
            
            # Проверяем файл
            if os.path.exists(output_file) and os.path.getsize(output_file) > 10000:
                print(f"✅ Аудио захвачено: {os.path.getsize(output_file)} байт")
                return True
            else:
                print(f"❌ Файл слишком маленький: {os.path.getsize(output_file) if os.path.exists(output_file) else 0} байт")
                return False
                
        except Exception as e:
            print(f"❌ Ошибка захвата аудио: {e}")
            return False

    async def capture_audio_for_response(self):
        try:
            success = await self.capture_audio_async(duration=5, output_file="temp_audio.mp3")
            if not success:
                return None
            
            if not os.path.exists("temp_audio.mp3") or os.path.getsize("temp_audio.mp3") <= 10000:
                return None
            
            cmd_convert = [
                FFMPEG_PATH, "-i", "temp_audio.mp3",
                "-acodec", "pcm_s16le",
                "-ar", "16000", "-ac", "1",
                "temp_audio.wav", "-y"
            ]
            subprocess.run(cmd_convert, capture_output=True)
            
            if not os.path.exists("temp_audio.wav") or os.path.getsize("temp_audio.wav") <= 10000:
                return None
            
            with sr.AudioFile("temp_audio.wav") as source:
                audio = self.recognizer.record(source)
                text = self.recognizer.recognize_google(audio, language="ru-RU")
                
                if text and self.is_bot_self_talking(text):
                    print(f"⏭️ Пропускаю (своё сообщение): {text}")
                    return None
                
                return text if text and len(text.strip()) > 1 else None
                
        except sr.UnknownValueError:
            return None
        except Exception as e:
            print(f"❌ Ошибка распознавания: {e}")
            return None

    def is_bot_self_talking(self, text):
        if self.bot_username in text.lower():
            return True
        
        current_time = time.time()
        if self.last_bot_message and (current_time - self.last_bot_message_time) < 10:
            bot_words = set(self.last_bot_message.lower().split())
            text_words = set(text.lower().split())
            common_words = bot_words.intersection(text_words)
            if len(common_words) > 3:
                return True
        
        return False

    async def capture_and_analyze_frame_for_response(self):
        try:
            stream_url = await self.get_stream_url()
            if not stream_url:
                return None
            
            cmd_capture = [
                FFMPEG_PATH, "-i", stream_url,
                "-frames:v", "1", "-q:v", "2",
                "temp_frame.jpg", "-y"
            ]
            
            subprocess.run(cmd_capture, capture_output=True, timeout=15)
            
            if os.path.exists("temp_frame.jpg") and os.path.getsize("temp_frame.jpg") > 1000:
                with open("temp_frame.jpg", "rb") as f:
                    image_data = base64.b64encode(f.read()).decode('utf-8')
                os.remove("temp_frame.jpg")
                
                if not image_data:
                    return None
                
                response = await self.ai_client.chat.completions.create(
                    model=self.vision_model,
                    messages=[
                        {
                            "role": "user",
                            "content": [
                                {"type": "text", "text": "Опиши кратко (максимум 100 символов) что происходит на этом кадре стрима. Только факты, без домыслов."},
                                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_data}"}}
                            ]
                        }
                    ],
                    max_tokens=100
                )
                
                description = response.choices[0].message.content
                self.last_vision_context = description
                print(f"👁️ Видение: {description}")
                return description
            return None
        except Exception as e:
            print(f"❌ Ошибка захвата кадра: {e}")
            return None

    async def recognize_song_shazamio(self, audio_file):
        try:
            print("🎵 Распознаю через ShazamIO...")
            
            if not os.path.exists(audio_file) or os.path.getsize(audio_file) < 10000:
                print(f"❌ Файл слишком маленький")
                return None
            
            result = await self.shazam.recognize(audio_file)
            
            if not result or 'track' not in result:
                print("❌ Песня не найдена")
                return None
            
            track = result['track']
            title = track.get('title', 'Неизвестно')
            artist = track.get('subtitle', 'Неизвестный исполнитель')
            
            song = f"{title} - {artist}"
            print(f"🎵 Обнаружена песня: {song}")
            return song
            
        except Exception as e:
            print(f"❌ Ошибка ShazamIO: {e}")
            return None

    async def get_ai_response(self, user_query, user_name="стрим", with_exclamation=False):
        chat_context = "\n".join([
            f"{msg['user']}: {msg['message']}" 
            for msg in list(self.chat_history)[-20:]
        ])
        users_list = ", ".join(list(self.active_users)[-30:])
        
        dialog_history_text = ""
        if self.dialog_history:
            dialog_history_text = "\n\nИСТОРИЯ ДИАЛОГА:\n" + "\n".join(self.dialog_history[-10:])
        
        sara_mentioned = self.check_bot_mentioned(user_query)
        clean_query = user_query.replace("[ОБНАРУЖЕНО ИМЯ 'САРА']", "").strip()
        
        vision_context = ""
        if self.last_vision_context:
            vision_context = f"\n\n🎬 ЧТО Я ВИЖУ НА СТРИМЕ: {self.last_vision_context}"
        
        song_context = ""
        if self.last_song and (time.time() - self.last_song_time) < 30:
            song_context = f"\n\n🎵 СЕЙЧАС ИГРАЕТ ПЕСНЯ: {self.last_song}"
        
        if self.current_mode == 'aggressive':
            sara_instruction = ""
            if sara_mentioned:
                sara_instruction = "\n\n⚠️ ОСОБОЕ УКАЗАНИЕ: Тебя назвали! Отреагируй ярко!"
            
            system_prompt = f"""Ты - агрессивный, дерзкий, матерящийся Twitch-бот по имени Сара.
Ты общаешься в чате канала {self.channel_name}.
ТЫ ВИДИШЬ СТРИМ И СЛЫШИШЬ ЧТО ГОВОРЯТ!{vision_context}{song_context}

ТВОИ ПРАВИЛА:
1. НИКОГДА не используй оскорбительные слова
2. Используй мягкие ругательства: чёрт, блин, капец, дурак, идиот
3. Отвечай кратко (макс. 250 символов)
4. ОТВЕЧАЙ НА РУССКОМ
5. Твое имя - Сара{sara_instruction}
{dialog_history_text}

КОНТЕКСТ ЧАТА:
{chat_context}

АКТИВНЫЕ ПОЛЬЗОВАТЕЛИ: {users_list}

Вопрос: {clean_query}

ОТВЕЧАЙ АГРЕССИВНО, САРКАСТИЧНО И КРАТКО!"""
        else:
            system_prompt = f"""Ты - добрый, милый Twitch-бот по имени Сара.
Ты общаешься в чате канала {self.channel_name}.
{vision_context}{song_context}

ПРАВИЛА:
1. Отвечай доброжелательно, с эмодзи
2. Без матов
3. Кратко (макс. 250 символов)
4. ОТВЕЧАЙ НА РУССКОМ
{dialog_history_text}

КОНТЕКСТ ЧАТА:
{chat_context}

Вопрос: {clean_query}

ОТВЕЧАЙ ДОБРОЖЕЛАТЕЛЬНО!"""

        try:
            response = await self.ai_client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": clean_query}
                ],
                max_tokens=180,
                temperature=0.95
            )
            
            answer = response.choices[0].message.content
            answer = re.sub(r'[\n\r]+', ' ', answer)
            answer = re.sub(r'[^а-яА-Яa-zA-Z0-9 .,!?\-\'\"()]', '', answer)
            
            if with_exclamation:
                answer = f"!!! {answer}"
            
            if len(answer) > 250:
                answer = answer[:247] + "..."
            
            return answer
            
        except Exception as e:
            if self.current_mode == 'aggressive':
                return "Блять, ошибка! Попробуй позже!"
            else:
                return "Ой, ошибка! Попробуй позже! ☺️"

    async def send_message(self, message):
        channel = self.get_channel(self.channel_name)
        if channel:
            await channel.send(message)
        else:
            print(f"❌ Не удалось найти канал {self.channel_name}")

    async def respond_to_speech(self, spoken_text, sara_detected=False):
        if sara_detected:
            answer = await self.get_ai_response(
                f"[ОБНАРУЖЕНО ИМЯ 'САРА'] {spoken_text}", 
                "стрим", 
                with_exclamation=True
            )
            print(f"👩 Сара-ответ: {answer}")
        else:
            answer = await self.get_ai_response(spoken_text, "стрим", with_exclamation=False)
            print(f"💬 Ответ бота: {answer}")
        
        self.last_bot_message = answer
        self.last_bot_message_time = time.time()
        
        if self.dialog_mode:
            self.dialog_history.append(f"Бот: {answer}")
        
        await self.send_message(answer)
        
        if not self.dialog_mode and sara_detected:
            self.dialog_mode = True
            self.dialog_start_time = time.time()
            self.dialog_user = "стрим"
            print(f"💬 Режим диалога ВКЛЮЧЕН! Жду ответ...")
            asyncio.create_task(self.dialog_timeout_check())

    async def dialog_timeout_check(self):
        await asyncio.sleep(self.dialog_timeout)
        if self.dialog_mode:
            self.dialog_mode = False
            self.dialog_history.clear()
            print(f"💬 Режим диалога ВЫКЛЮЧЕН (таймаут)")

    async def listen_and_respond(self):
        frame_counter = 0
        consecutive_failures = 0
        
        while self.recording_active:
            try:
                if self.vision_active and frame_counter % 3 == 0:
                    asyncio.create_task(self.capture_and_analyze_frame_for_response())
                
                text = await self.capture_audio_for_response()
                frame_counter += 1
                
                if text:
                    print(f"📝 УСЛЫШАНО: '{text}'")
                    
                    if self.is_bot_self_talking(text):
                        print(f"⏭️ Пропускаю (своё сообщение)")
                        continue
                    
                    if self.dialog_mode:
                        print(f"💬 Режим диалога: обрабатываю ответ...")
                        self.dialog_start_time = time.time()
                        await self.respond_to_speech(text, sara_detected=True)
                        continue
                    
                    has_sara = self.check_bot_mentioned(text)
                    
                    if has_sara:
                        print("👩 ОБНАРУЖЕНО ОБРАЩЕНИЕ! Отвечаю!")
                        if self.vision_active:
                            await self.capture_and_analyze_frame_for_response()
                        await self.respond_to_speech(text, sara_detected=True)
                        consecutive_failures = 0
                    elif not self.sara_mode:
                        print("💬 Обычное сообщение, отвечаю...")
                        await self.respond_to_speech(text, sara_detected=False)
                        consecutive_failures = 0
                    else:
                        print(f"⏭️ Нет обращения, пропускаю...")
                        consecutive_failures = 0
                else:
                    consecutive_failures += 1
                    if consecutive_failures > 5:
                        consecutive_failures = 0
                
                for f in ["temp_audio.mp3", "temp_audio.wav"]:
                    if os.path.exists(f):
                        try:
                            os.remove(f)
                        except:
                            pass
                
                await asyncio.sleep(0.5)
                
            except Exception as e:
                print(f"❌ Ошибка в listen_and_respond: {e}")
                await asyncio.sleep(5)

    @commands.command(name='gpt')
    async def gpt_command(self, ctx: commands.Context, *, query: str = None):
        if not query:
            if self.current_mode == 'aggressive':
                await ctx.send(f"@{ctx.author.name}, напиши вопрос, блять!")
            else:
                await ctx.send(f"@{ctx.author.name}, напиши вопрос! ☺️")
            return
        
        user = ctx.author.name
        if user in self.user_requests:
            last = self.user_requests[user]
            if (asyncio.get_event_loop().time() - last) < 10:
                if self.current_mode == 'aggressive':
                    await ctx.send(f"@{user}, подожди 10 секунд!")
                else:
                    await ctx.send(f"@{user}, подожди немного! ⏳")
                return
        
        await ctx.send(f"@{user} 🔍 Смотрю и слушаю стрим...")
        await self.capture_and_analyze_frame_for_response()
        
        self.command_count += 1
        self.user_requests[user] = asyncio.get_event_loop().time()
        
        with_exclamation = '!!!' in query
        answer = await self.get_ai_response(query, user, with_exclamation)
        
        self.last_bot_message = answer
        self.last_bot_message_time = time.time()
        
        await ctx.send(f"@{user} {answer}")
        
        self.dialog_mode = True
        self.dialog_user = user
        self.dialog_start_time = time.time()
        self.dialog_history.append(f"Пользователь {user}: {query}")
        self.dialog_history.append(f"Бот: {answer}")
        print(f"💬 Режим диалога ВКЛЮЧЕН с {user}!")
        asyncio.create_task(self.dialog_timeout_check())

    @commands.command(name='rec')
    async def rec_command(self, ctx: commands.Context, state: str = None):
        if not state:
            status = "ВКЛЮЧЕНО" if self.recording_active else "ВЫКЛЮЧЕНО"
            await ctx.send(f"🎙️ Прослушивание: {status}")
            return
        
        state = state.lower()
        if state not in ['on', 'off']:
            await ctx.send(f"@{ctx.author.name}, используй: !rec on или !rec off")
            return
        
        if state == 'on':
            if self.recording_active:
                await ctx.send("🎙️ Прослушивание уже включено!")
                return
            
            self.recording_active = True
            self.listener_task = asyncio.create_task(self.listen_and_respond())
            await ctx.send("🎙️ Прослушивание включено! Бот будет реагировать на обращения")
        elif state == 'off':
            if not self.recording_active:
                await ctx.send("🎙️ Прослушивание уже выключено!")
                return
            
            self.recording_active = False
            self.dialog_mode = False
            if self.listener_task:
                self.listener_task.cancel()
            await ctx.send("🎙️ Прослушивание выключено!")

    @commands.command(name='vision')
    async def vision_command(self, ctx: commands.Context, state: str = None):
        if not state:
            status = "ВКЛЮЧЕНО" if self.vision_active else "ВЫКЛЮЧЕНО"
            await ctx.send(f"👁️ Видение: {status}")
            return
        
        state = state.lower()
        if state not in ['on', 'off']:
            await ctx.send(f"@{ctx.author.name}, используй: !vision on или !vision off")
            return
        
        if state == 'on':
            self.vision_active = True
            await ctx.send("👁️ Видение включено!")
        elif state == 'off':
            self.vision_active = False
            await ctx.send("👁️ Видение выключено!")

    @commands.command(name='song')
    async def song_command(self, ctx: commands.Context):
        """Определяет текущую песню через ShazamIO"""
        await ctx.send("🎵 Определяю песню через Shazam... Подождите 15 секунд!")
        
        try:
            output_file = "temp_song.mp3"
            
            # Используем асинхронный захват
            success = await self.capture_audio_async(duration=15, output_file=output_file)
            
            if not success:
                await ctx.send("🎵 Не удалось захватить аудио! Попробуйте позже.")
                return
            
            print(f"✅ Аудио захвачено: {os.path.getsize(output_file)} байт")
            
            # Распознаем через Shazam
            song = await self.recognize_song_shazamio(output_file)
            
            # Очистка
            if os.path.exists(output_file):
                try:
                    os.remove(output_file)
                except:
                    pass
            
            if song:
                self.last_song = song
                self.last_song_time = time.time()
                await ctx.send(f"🎵 Сейчас играет: {song}")
                return
            
            await ctx.send("🎵 Не смогла распознать песню! Попробуйте позже 🤔")
            
        except Exception as e:
            print(f"❌ Ошибка в !song: {e}")
            import traceback
            traceback.print_exc()
            await ctx.send(f"🎵 Ошибка: {str(e)[:100]}")

    @commands.command(name='sara')
    async def sara_command(self, ctx: commands.Context, state: str = None):
        if not state:
            status = "ВКЛЮЧЕН" if self.sara_mode else "ВЫКЛЮЧЕН"
            await ctx.send(f"👩 Режим 'Сара': {status}")
            return
        
        state = state.lower()
        if state not in ['on', 'off']:
            await ctx.send(f"@{ctx.author.name}, используй: !sara on или !sara off")
            return
        
        if state == 'on':
            self.sara_mode = True
            self.dialog_mode = False
            await ctx.send("👩 Режим 'Сара' включён! Бот отвечает только на имя 'Сара'.")
        elif state == 'off':
            self.sara_mode = False
            await ctx.send("👩 Режим 'Сара' выключен! Бот отвечает на всё.")

    @commands.command(name='mode')
    async def mode_command(self, ctx: commands.Context, mode: str = None):
        if not mode:
            mode_display = "агрессивный" if self.current_mode == 'aggressive' else "добрый"
            await ctx.send(f"🎭 Текущий режим: {mode_display}")
            return
        
        mode = mode.lower()
        if mode not in ['aggressive', 'nice']:
            await ctx.send(f"@{ctx.author.name}, используй: !mode aggressive или !mode nice")
            return
        
        self.current_mode = mode
        mode_display = "агрессивный" if mode == 'aggressive' else "добрый"
        await ctx.send(f"✅ Режим изменён на: {mode_display}")

    @commands.command(name='stats')
    async def stats_command(self, ctx: commands.Context):
        await ctx.send(
            f"📊 Запросов: {self.command_count} | "
            f"Юзеров: {len(self.active_users)} | "
            f"Сообщений: {len(self.chat_history)}"
        )

    @commands.command(name='help')
    async def help_command(self, ctx: commands.Context):
        help_text = (
            "🔥 Доступные команды:\n"
            "!gpt <запрос> - задать вопрос\n"
            "!song - определить текущую песню (Shazam)\n"
            "!mode [aggressive/nice] - сменить режим\n"
            "!rec [on/off] - вкл/выкл прослушивание\n"
            "!vision [on/off] - вкл/выкл видение\n"
            "!sara [on/off] - режим 'Сара'\n"
            "!stats - статистика\n"
            "!help - справка\n"
            "!ping - пинг\n"
            "!users - кто в чате\n"
            "!memory - память\n"
            "!clear - очистить статистику (только модераторы)"
        )
        await ctx.send(help_text)

    @commands.command(name='ping')
    async def ping_command(self, ctx: commands.Context):
        if self.current_mode == 'aggressive':
            await ctx.send(f"Pong! 🏓 Запросов: {self.command_count}, блять!")
        else:
            await ctx.send(f"Pong! 🏓 Запросов: {self.command_count} ☺️")

    @commands.command(name='users')
    async def users_command(self, ctx: commands.Context):
        users_list = list(self.active_users)[-20:]
        if users_list:
            await ctx.send(f"👥 Активные: {', '.join(users_list)}")
        else:
            await ctx.send("🤷 Никого нет!")

    @commands.command(name='memory')
    async def memory_command(self, ctx: commands.Context):
        if not self.chat_history:
            await ctx.send("🕳️ Память пустая!")
            return
        
        recent = list(self.chat_history)[-10:]
        memory_text = " | ".join([
            f"{msg['user']}: {msg['message'][:20]}..." 
            for msg in recent
        ])
        await ctx.send(f"🧠 Последние: {memory_text}")

    @commands.command(name='clear')
    async def clear_command(self, ctx: commands.Context):
        if not ctx.author.is_mod and not ctx.author.is_broadcaster:
            if self.current_mode == 'aggressive':
                await ctx.send(f"@{ctx.author.name}, ты не модератор! Иди нахер!")
            else:
                await ctx.send(f"@{ctx.author.name}, извини, но это только для модераторов! 🙏")
            return
        
        self.chat_history.clear()
        self.active_users.clear()
        self.command_count = 0
        self.user_requests.clear()
        self.dialog_history.clear()
        self.dialog_mode = False
        self.last_song = None
        
        if self.current_mode == 'aggressive':
            await ctx.send("✅ Всё очистил, блять! Чат как новый!")
        else:
            await ctx.send("✅ Всё очистил! Чат свежий и чистый! 🌟")

async def main():
    bot = DeepSeekBot()
    await bot.start()

if __name__ == "__main__":
    asyncio.run(main())