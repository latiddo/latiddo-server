# --- Etapa 1: ffmpeg MÍNIMO para el paso 0 de la Música (leer 2 s de la emisora como la lee el robot).
# Misma versión que el ffmpeg del robot (Debian 7.1.5-0+deb13u1, cuyo .orig.tar.xz es este tarball oficial:
# misma sha256), pero solo con red (http/https), TLS con el OpenSSL de la imagen base y los demuxers,
# decodificadores y filtros de audio de las emisoras de radio. Sin codificadores salvo PCM: ~pocos MB en vez de
# los ~450 MB del paquete completo. LGPL-3.0-or-later (--enable-version3 por OpenSSL 3).
FROM python:3.12-slim AS ffmpeg
ARG FFMPEG_VERSION=7.1.5
ARG FFMPEG_SHA256=de668509caf9e35e3cd162473441fdb29538c6d96ed080292b3cf9e6fc5d558f
RUN apt-get update && apt-get install -y --no-install-recommends build-essential pkg-config libssl-dev curl \
      ca-certificates xz-utils && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /tmp/ffmpeg.tar.xz "https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz" \
 && echo "${FFMPEG_SHA256}  /tmp/ffmpeg.tar.xz" | sha256sum -c - \
 && tar -xJf /tmp/ffmpeg.tar.xz -C /tmp && cd "/tmp/ffmpeg-${FFMPEG_VERSION}" \
 && ./configure --prefix=/opt/ffmpeg --disable-everything --disable-autodetect --disable-doc --disable-debug \
      --disable-ffplay --disable-ffprobe --disable-avdevice --disable-swscale --disable-x86asm \
      --enable-version3 --enable-openssl --enable-swresample \
      --enable-protocol=http,https,tcp,tls,httpproxy,crypto,file,pipe \
      --enable-demuxer=mp3,aac,ogg,flac,wav,mov,matroska,mpegts,hls,asf,ac3,eac3,loas \
      --enable-decoder=mp1,mp1float,mp2,mp2float,mp3,mp3float,aac,aac_fixed,aac_latm,vorbis,opus,flac,alac,ac3,eac3,wmav1,wmav2,pcm_s16le,pcm_s16be,pcm_s24le,pcm_s32le,pcm_f32le,pcm_u8,pcm_alaw,pcm_mulaw \
      --enable-parser=mpegaudio,aac,aac_latm,vorbis,opus,flac,ac3 \
      --enable-bsf=aac_adtstoasc \
      --enable-filter=abuffer,abuffersink,aformat,anull,aresample,atrim,asetnsamples \
      --enable-encoder=pcm_s16le --enable-muxer=pcm_s16le,null \
 && make -j"$(nproc)" && make install && strip /opt/ffmpeg/bin/ffmpeg

# --- Etapa 2: el panel (y el aplicador, misma imagen)
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=ffmpeg /opt/ffmpeg/bin/ffmpeg /usr/local/bin/ffmpeg
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ ./app/
RUN useradd --system --uid 10001 --no-create-home latiddo
USER latiddo
EXPOSE 8090
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090"]
