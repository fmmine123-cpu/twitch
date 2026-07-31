import os
import requests

# Ссылка на статическую сборку ffmpeg (для Linux amd64)
url = "https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz"

print("📥 Скачиваю ffmpeg...")
response = requests.get(url, stream=True)

with open("ffmpeg.tar.xz", "wb") as f:
    for chunk in response.iter_content(chunk_size=8192):
        f.write(chunk)

print("✅ Скачано! Распаковываю...")
import tarfile
with tarfile.open("ffmpeg.tar.xz", "r:xz") as tar:
    tar.extractall()

print("✅ Распаковано! Ищу ffmpeg...")
import glob
folders = glob.glob("ffmpeg-*")
if not folders:
    print("❌ Не найдена папка с ffmpeg!")
    exit(1)

ffmpeg_folder = folders[0]
print(f"📁 Найдена папка: {ffmpeg_folder}")

for root, dirs, files in os.walk(ffmpeg_folder):
    for file in files:
        if file == "ffmpeg":
            src = os.path.join(root, file)
            dst = "ffmpeg"
            os.rename(src, dst)
            print(f"✅ ffmpeg перемещён в {dst}")
            os.chmod(dst, 0o755)
            print("✅ ffmpeg готов!")
            exit(0)

print("❌ ffmpeg не найден!")