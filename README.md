# Jetson Nano 2GB — Hedef Kilitli Yüz Takibi ve Otonom Devriye Sistemi

NVIDIA Jetson Nano 2GB, USB Webcam ve PCA9685 16-kanallı PWM servo sürücü kartı kullanılarak geliştirilmiş; bilgisayar veya monitör bağlantısı olmadan kendi başına çalışabilen, **hedef kilitli gerçek zamanlı yüz takibi**, **akıllı sinüzoidal devriye** ve **canlı web komuta merkezi** içeren otonom kamera takip sistemidir.

## Özellikler

- **Sıfır Gecikmeli Kamera Okuma (Multi-Threading):** Ayrı kamera okuma iş parçacığı (`thread`) ile OpenCV kare tamponu gecikmesi ortadan kaldırılır.
- **Hedef Kilitleme (Target Locking):** Kadraja birden fazla yüz girdiğinde kamera iki kişi arasında gidip gelmez; Nearest-Neighbor tabanlı takip ile kilitlendiği yüzü (**yeşil `KILITLI` kutu**) takip etmeye devam eder.
- **PD Kontrolcü + EMA Yumuşatma Filtresi:** Üstel hareketli ortalama (EMA), Oransal-Türevsel (PD) kontrol ve merkez ölü bölge (deadzone) sayesinde sarsıntısız, gimbal benzeri pürüzsüz hareket sağlar.
- **Otomatik Sinüzoidal Devriye Modu:** 5 saniye boyunca yüz tespit edilmezse kamera otomatik olarak `35°` göz hizasında sinüs dalgalı taramaya geçer; 2 kare üst üste yüz tespit edildiğinde anında takibe geri döner.
- **Canlı Web Komuta Merkezi (Flask):** Tarayıcı üzerinden canlı kamera görüntüsü, FPS, Jetson sıcaklığı (°C), mod geçişi, devriye yükseklik ayarı, servoları susturma ve tek tuşla **güvenli kapatma** sunar.
- **Tam Otonom Çalışma (`systemd`):** Güç verildiğinde SSH veya monitör gerektirmeden arka planda otomatik başlar.

---

## Donanım Listesi

| Bileşen | Açıklama |
| :--- | :--- |
| **NVIDIA Jetson Nano 2GB Developer Kit** | JetPack 4.6.x (L4T R32.7 / Ubuntu 18.04), 5W serin mod (`nvpmodel -m 1`) |
| **PCA9685 16-Kanal 12-Bit PWM Sürücü** | I2C Bus 1 (`0x40`) üzerinden donanımsal, titremesiz PWM üretimi |
| **2× Servo Motor + Pan-Tilt Kiti** | Kanal 0: Pan (sağ-sol), Kanal 1: Tilt (yukarı-aşağı) |
| **USB Webcam (UVC)** | `/dev/video0` üzerinden tak-çalıştır görüntü kaynağı |
| **Harici 5V 2A–3A Güç Kaynağı** | Servoların motor gücünü Jetson Nano'dan izole etmek için |
| **USB Wi-Fi Adaptörü** | Kablosuz SSH ve canlı web arayüzü erişimi için |

---

## Sistem Mimarisi ve Bağlantı Şeması

```mermaid
flowchart LR
    subgraph JETSON["Jetson Nano 2GB (J6 40-Pin)"]
        J1["Pin 1 (3.3V)"]
        J3["Pin 3 (I2C1_SDA)"]
        J5["Pin 5 (I2C1_SCL)"]
        J6["Pin 6 (GND)"]
        CAM["USB Webcam (/dev/video0)"]
    end

    subgraph PSU["Harici 5V 2A-3A Güç"]
        P5V["+5V (Kırmızı)"]
        PGND["GND (Siyah)"]
    end

    subgraph PCA["PCA9685 (I2C: 0x40)"]
        VCC["VCC"]
        SDA["SDA"]
        SCL["SCL"]
        GND1["GND"]
        VP["Klemens V+"]
        GND2["Klemens GND"]
        CH0["Kanal 0 (Pan)"]
        CH1["Kanal 1 (Tilt)"]
    end

    J1 --> VCC
    J3 --> SDA
    J5 --> SCL
    J6 --> GND1
    P5V --> VP
    PGND --> GND2
    CH0 --> S0["Pan Servosu"]
    CH1 --> S1["Tilt Servosu"]
```

### Pin Bağlantı Tablosu

| Jetson Nano 2GB (J6) | PCA9685 | Görevi |
| :--- | :--- | :--- |
| **Pin 1** (`3.3V`) | `VCC` | Mantık devresi beslemesi |
| **Pin 3** (`SDA`) | `SDA` | I2C veri hattı |
| **Pin 5** (`SCL`) | `SCL` | I2C saat hattı |
| **Pin 6** (`GND`) | `GND` | Ortak toprak |
| *Harici 5V (+)* | *Yeşil Klemens `V+`* | Servo motor beslemesi |
| *Harici 5V (-)* | *Yeşil Klemens `GND`* | Servo motor toprağı |

---

## Kurulum ve Çalıştırma

### 1. Gerekli Paketlerin Kurulumu
```bash
sudo apt update
sudo apt install -y python3-opencv python3-flask python3-smbus opencv-data i2c-tools
```

### 2. I2C ve Donanım Testi
PCA9685 kartının `0x40` adresinde algılandığını doğrulayın ve servoları test edin:
```bash
sudo i2cdetect -y -r 1
sudo python3 test_servo.py
```

### 3. Serin Mod (Önerilen) ve Uygulamayı Çalıştırma
```bash
sudo nvpmodel -m 1
sudo python3 robot_takip.py
```
Çalıştıktan sonra aynı ağdaki herhangi bir telefon veya bilgisayar tarayıcısından web panelini açabilirsiniz:
```text
http://<JETSON_IP_ADRESI>:5000
```

### 4. Otonom Açılış (`systemd` Servisi)
Cihaz fişe takıldığında kodun otomatik başlaması için:
```bash
sudo cp robot-takip.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable robot-takip.service
sudo systemctl start robot-takip.service
```

---

## Proje Dosya Yapısı

- `robot_takip.py`: Hedef kilitli yüz takibi, PD kontrolcü, sinüzoidal devriye ve Flask web komuta merkezi.
- `test_servo.py`: PCA9685 I2C bağlantısı ve Pan/Tilt servo hareket doğrulama betiği.
- `robot-takip.service`: Açılışta otomatik başlatma için `systemd` servis tanımı.
