import cv2
import time
import os
import math
import signal
import threading
import smbus
from flask import Flask, Response, jsonify

# --- ANA AYARLAR ---
PAN_KANAL = 0
TILT_KANAL = 1
PAN_YON = -1          # Ters donerse +1 yap
TILT_YON = 1          # Ters donerse -1 yap

# PD Kontrol ve Yumusaklik (Gimbal hissi)
KP_X = 0.042          # Yatay tepki hizi
KD_X = 0.015          # Yatay frenleme (titreme onleyici)
KP_Y = 0.038          # Dikey tepki hizi
KD_Y = 0.012          # Dikey frenleme
MAX_ADIM = 4.5        # Tek karede max derece degisimi
OLU_BOLGE = 28        # Merkezde titreme onleyici olu bolge (px)
EMA_ALFA = 0.45       # Yuz konumu yumusatma katsayisi

# Kilitleme ve Devriye
KILIT_MESAFE = 150    # Kilitli yuzun arama yaricapi (px)
KILIT_SURE = 1.6      # Yuz kaybolunca kilidi koruma suresi (sn)
DEVRIYE_BEKLEME = 5.0 # Kac saniye yuz yoksa devriyeye gecsin
DEVRIYE_HIZ = 0.55    # Devriye tarama hizi (daha yavas icin 0.35)

# --- PCA9685 SURUCU ---
bus = smbus.SMBus(1)
ADDR = 0x40
servo_kilit = threading.Lock()


def pca_baslat():
    bus.write_byte_data(ADDR, 0x00, 0x10)
    bus.write_byte_data(ADDR, 0xFE, 121)
    bus.write_byte_data(ADDR, 0x00, 0x00)
    time.sleep(0.01)
    bus.write_byte_data(ADDR, 0x00, 0xA0)


def aci_ayarla(kanal, aci):
    aci = max(15.0, min(165.0, aci))
    pulse = int(102 + (aci / 180.0) * (512 - 102))
    reg = 0x06 + 4 * kanal
    with servo_kilit:
        bus.write_byte_data(ADDR, reg, 0)
        bus.write_byte_data(ADDR, reg + 1, 0)
        bus.write_byte_data(ADDR, reg + 2, pulse & 0xFF)
        bus.write_byte_data(ADDR, reg + 3, pulse >> 8)


def servolari_sustur():
    with servo_kilit:
        for k in (PAN_KANAL, TILT_KANAL):
            for i in range(4):
                bus.write_byte_data(ADDR, 0x06 + 4 * k + i, 0)


def sicaklik_oku():
    try:
        with open("/sys/devices/virtual/thermal/thermal_zone0/temp") as f:
            return round(int(f.read().strip()) / 1000.0, 1)
    except Exception:
        return 0.0


pca_baslat()

# --- HAAR CASCADE ---
cascade_yollari = [
    "/usr/share/opencv/haarcascades/haarcascade_frontalface_default.xml",
    "/usr/share/opencv4/haarcascades/haarcascade_frontalface_default.xml",
]
if hasattr(cv2, "data"):
    cascade_yollari.insert(0, cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
face_cascade = cv2.CascadeClassifier(next(p for p in cascade_yollari if os.path.exists(p)))

# --- GLOBAL DURUM ---
normal_tilt = 35.0    # Devriye ve baslangic goz hizasi
pan_aci = 90.0
tilt_aci = normal_tilt
mod = "takip"         # "takip", "devriye", "bekle"
calisiyor = True
fps_deger = 0.0

ham_kare = None
ham_kilit = threading.Lock()
islenmis_kare = None
islenmis_kilit = threading.Lock()
kilit_sifirla_istek = False

aci_ayarla(PAN_KANAL, pan_aci)
aci_ayarla(TILT_KANAL, tilt_aci)


# --- 1. SIFIR GECIKMELI KAMERA OKUYUCU ---
def kamera_okuyucu():
    global ham_kare
    cap = cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

    while calisiyor:
        ret, frame = cap.read()
        if ret:
            with ham_kilit:
                ham_kare = frame
        else:
            time.sleep(0.02)
    cap.release()


# --- 2. OPTIMAL YUZ TAKIBI + AKILLI DEVRIYE ---
def takip_dongusu():
    global pan_aci, tilt_aci, mod, islenmis_kare, fps_deger, kilit_sifirla_istek

    kilitli_merkez = None
    yumusak_x, yumusak_y = None, None
    onceki_hata_x, onceki_hata_y = 0.0, 0.0
    son_gorulme = time.time()
    devriye_faz = 0.0
    devriye_yuz_sayac = 0
    son_zaman = time.time()

    print("Optimal Yuz Takibi + Devriye basladi -> http://<JETSON_IP>:5000")

    while calisiyor:
        with ham_kilit:
            if ham_kare is None:
                time.sleep(0.01)
                continue
            frame = ham_kare.copy()

        simdi = time.time()
        dt = max(0.001, simdi - son_zaman)
        son_zaman = simdi
        fps_deger = fps_deger * 0.85 + (1.0 / dt) * 0.15

        if kilit_sifirla_istek:
            kilitli_merkez = None
            yumusak_x = yumusak_y = None
            kilit_sifirla_istek = False

        h, w = frame.shape[:2]
        cx_merkez, cy_merkez = w // 2, h // 2

        if mod in ("takip", "devriye"):
            kucuk = cv2.resize(frame, (320, 240))
            gri = cv2.cvtColor(kucuk, cv2.COLOR_BGR2GRAY)
            yuzler_raw = face_cascade.detectMultiScale(
                gri, scaleFactor=1.18, minNeighbors=6, minSize=(32, 32)
            )
            yuzler = [(x * 2, y * 2, fw * 2, fh * 2) for (x, y, fw, fh) in yuzler_raw]

            cv2.drawMarker(frame, (cx_merkez, cy_merkez), (255, 255, 0), cv2.MARKER_CROSS, 18, 1)

            if mod == "devriye":
                if len(yuzler) > 0:
                    devriye_yuz_sayac += 1
                    if devriye_yuz_sayac >= 2:
                        mod = "takip"
                        kilitli_merkez = None
                        yumusak_x = yumusak_y = None
                        onceki_hata_x = onceki_hata_y = 0.0
                        son_gorulme = simdi
                        devriye_yuz_sayac = 0
                else:
                    devriye_yuz_sayac = 0
                    devriye_faz += dt * DEVRIYE_HIZ
                    pan_aci = 90.0 + 55.0 * math.sin(devriye_faz)
                    tilt_aci += (normal_tilt - tilt_aci) * 0.15
                    aci_ayarla(PAN_KANAL, pan_aci)
                    aci_ayarla(TILT_KANAL, tilt_aci)
                    cv2.putText(frame, "DEVRIYE: YUZ ARANIYOR...", (10, 58),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (96, 165, 250), 2)

            if mod == "takip":
                secilen = None
                if yuzler:
                    if kilitli_merkez is not None:
                        en_yakin = min(
                            yuzler,
                            key=lambda b: math.hypot((b[0] + b[2] // 2) - kilitli_merkez[0],
                                                     (b[1] + b[3] // 2) - kilitli_merkez[1])
                        )
                        if math.hypot((en_yakin[0] + en_yakin[2] // 2) - kilitli_merkez[0],
                                      (en_yakin[1] + en_yakin[3] // 2) - kilitli_merkez[1]) < KILIT_MESAFE:
                            secilen = en_yakin
                    else:
                        secilen = max(yuzler, key=lambda b: b[2] * b[3])

                if secilen is not None:
                    x, y, fw, fh = secilen
                    hx, hy = x + fw / 2.0, y + fh / 2.0
                    if yumusak_x is None:
                        yumusak_x, yumusak_y = hx, hy
                    else:
                        yumusak_x = EMA_ALFA * hx + (1.0 - EMA_ALFA) * yumusak_x
                        yumusak_y = EMA_ALFA * hy + (1.0 - EMA_ALFA) * yumusak_y
                    kilitli_merkez = (yumusak_x, yumusak_y)
                    son_gorulme = simdi
                else:
                    if kilitli_merkez is not None and (simdi - son_gorulme) > KILIT_SURE:
                        kilitli_merkez = None
                        yumusak_x = yumusak_y = None
                    if (simdi - son_gorulme) > DEVRIYE_BEKLEME:
                        clamped = max(-1.0, min(1.0, (pan_aci - 90.0) / 55.0))
                        devriye_faz = math.asin(clamped)
                        mod = "devriye"
                        kilitli_merkez = None
                        yumusak_x = yumusak_y = None

                for (x, y, fw, fh) in yuzler:
                    if secilen is not None and (x, y, fw, fh) == secilen:
                        cv2.rectangle(frame, (x, y), (x + fw, y + fh), (0, 255, 0), 3)
                        cv2.putText(frame, "KILITLI", (x, y - 8),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2)
                    else:
                        cv2.rectangle(frame, (x, y), (x + fw, y + fh), (0, 200, 255), 1)

                if secilen is not None:
                    hata_x = yumusak_x - cx_merkez
                    hata_y = yumusak_y - cy_merkez

                    if abs(hata_x) > OLU_BOLGE:
                        cikti_x = KP_X * hata_x + KD_X * (hata_x - onceki_hata_x)
                        adim_x = max(-MAX_ADIM, min(MAX_ADIM, cikti_x))
                        pan_aci = max(20.0, min(160.0, pan_aci + PAN_YON * adim_x))
                        aci_ayarla(PAN_KANAL, pan_aci)
                    if abs(hata_y) > OLU_BOLGE:
                        cikti_y = KP_Y * hata_y + KD_Y * (hata_y - onceki_hata_y)
                        adim_y = max(-MAX_ADIM, min(MAX_ADIM, cikti_y))
                        tilt_aci = max(20.0, min(145.0, tilt_aci + TILT_YON * adim_y))
                        aci_ayarla(TILT_KANAL, tilt_aci)

                    onceki_hata_x, onceki_hata_y = hata_x, hata_y

        cv2.putText(frame, f"MOD: {mod.upper()} | FPS:{int(fps_deger)} | Pan:{int(pan_aci)} Tilt:{int(tilt_aci)}",
                    (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (0, 255, 255), 2)

        with islenmis_kilit:
            islenmis_kare = frame


# --- FLASK WEB PANELI ---
app = Flask(__name__)


def kare_uret():
    while calisiyor:
        with islenmis_kilit:
            if islenmis_kare is None:
                time.sleep(0.02)
                continue
            ok, jpeg = cv2.imencode('.jpg', islenmis_kare, [cv2.IMWRITE_JPEG_QUALITY, 72])
        if ok:
            yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + jpeg.tobytes() + b'\r\n')
        time.sleep(0.035)


@app.route('/')
def index():
    return """
    <html><head><meta name="viewport" content="width=device-width,initial-scale=1">
    <style>
      body{background:#0f172a;color:#f8fafc;font-family:sans-serif;text-align:center;margin:0;padding:14px}
      img{max-width:96%;border:2px solid #22c55e;border-radius:12px;margin:10px 0}
      .btns{display:flex;flex-wrap:wrap;justify-content:center;gap:8px;margin:8px 0}
      button{padding:9px 14px;border:none;border-radius:8px;font-size:14px;font-weight:700;cursor:pointer;color:#fff}
      .b1{background:#22c55e} .b2{background:#3b82f6} .b3{background:#eab308;color:#111} .b4{background:#64748b} .b5{background:#8b5cf6}
      .info{font-size:14px;color:#cbd5e1;margin:6px 0}
    </style></head><body>
      <h2>Jetson Nano - Optimal Yuz Takibi & Devriye</h2>
      <div class="info">Mod: <b id="m">-</b> | FPS: <b id="f">-</b> | Sicaklik: <b id="t">-</b> C | Devriye Hizasi: <b id="nt">-</b></div>
      <img src="/video"/>
      <div class="btns">
        <button class="b1" onclick="fetch('/mod/takip')">Yuz Takibi</button>
        <button class="b2" onclick="fetch('/mod/devriye')">Devriye</button>
        <button class="b3" onclick="fetch('/kilit_sifirla')">Kilit Sifirla</button>
        <button class="b4" onclick="fetch('/mod/bekle')">Servolari Sustur</button>
      </div>
      <div class="btns">
        <button class="b5" onclick="fetch('/tilt/-5')">Devriye Yukari ▲</button>
        <button class="b5" onclick="fetch('/tilt/5')">Devriye Asagi ▼</button>
        <button style="background:#dc2626" onclick="if(confirm('Jetson Nano guvenle kapatilsin mi?')) fetch('/kapat').then(()=>alert('Kapatiliyor! 10 saniye sonra fisleri cekebilirsin.'))">Jetson'i Kapat</button>
      </div>
      <script>
        setInterval(()=>fetch('/durum').then(r=>r.json()).then(d=>{
          document.getElementById('m').textContent=d.mod.toUpperCase();
          document.getElementById('f').textContent=d.fps;
          document.getElementById('t').textContent=d.temp;
          document.getElementById('nt').textContent=d.nt;
        }), 500);
      </script>
    </body></html>
    """


@app.route('/video')
def video():
    return Response(kare_uret(), mimetype='multipart/x-mixed-replace; boundary=frame')


@app.route('/mod/<yeni_mod>')
def mod_degistir(yeni_mod):
    global mod
    if yeni_mod == "bekle":
        mod = "bekle"
        servolari_sustur()
    elif yeni_mod in ("takip", "devriye"):
        mod = yeni_mod
    return jsonify(ok=True, mod=mod)


@app.route('/kilit_sifirla')
def kilit_sifirla():
    global kilit_sifirla_istek
    kilit_sifirla_istek = True
    return jsonify(ok=True)


@app.route('/tilt/<fark>')
def tilt_ayarla(fark):
    global normal_tilt
    normal_tilt = max(20.0, min(135.0, normal_tilt + float(fark)))
    return jsonify(nt=int(normal_tilt))


@app.route('/durum')
def durum():
    return jsonify(mod=mod, fps=int(fps_deger), temp=sicaklik_oku(), nt=int(normal_tilt))


@app.route('/kapat')
def jetson_kapat():
    global mod, calisiyor
    mod = "bekle"
    calisiyor = False
    servolari_sustur()
    threading.Timer(0.8, lambda: os.system("shutdown -h now")).start()
    return jsonify(ok=True)


def temiz_cikis(sig, frame):
    global calisiyor
    print("\nKapatiliyor, servolar susturuluyor...")
    calisiyor = False
    servolari_sustur()
    os._exit(0)


signal.signal(signal.SIGINT, temiz_cikis)

if __name__ == '__main__':
    threading.Thread(target=kamera_okuyucu, daemon=True).start()
    threading.Thread(target=takip_dongusu, daemon=True).start()
    app.run(host='0.0.0.0', port=5000, threaded=True)
