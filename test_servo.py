import time
import smbus

bus = smbus.SMBus(1)
ADDR = 0x40

# PCA9685'i 50Hz (servo frekansi) olarak baslat
bus.write_byte_data(ADDR, 0x00, 0x10)
bus.write_byte_data(ADDR, 0xFE, 121)
bus.write_byte_data(ADDR, 0x00, 0x00)
time.sleep(0.01)
bus.write_byte_data(ADDR, 0x00, 0xA0)


def aci_ayarla(kanal, aci):
    aci = max(0, min(180, aci))
    pulse = int(102 + (aci / 180.0) * (512 - 102))
    reg = 0x06 + 4 * kanal
    bus.write_byte_data(ADDR, reg, 0)
    bus.write_byte_data(ADDR, reg + 1, 0)
    bus.write_byte_data(ADDR, reg + 2, pulse & 0xFF)
    bus.write_byte_data(ADDR, reg + 3, pulse >> 8)


def servolari_sustur():
    for k in (0, 1):
        for i in range(4):
            bus.write_byte_data(ADDR, 0x06 + 4 * k + i, 0)


if __name__ == "__main__":
    try:
        print("Ortaya aliniyor (90, 90)...")
        aci_ayarla(0, 90)
        aci_ayarla(1, 90)
        time.sleep(1)

        print("Pan (Kanal 0) saga-sola test...")
        aci_ayarla(0, 60)
        time.sleep(0.7)
        aci_ayarla(0, 120)
        time.sleep(0.7)
        aci_ayarla(0, 90)
        time.sleep(0.7)

        print("Tilt (Kanal 1) yukari-asagi test...")
        aci_ayarla(1, 70)
        time.sleep(0.7)
        aci_ayarla(1, 110)
        time.sleep(0.7)
        aci_ayarla(1, 90)
        time.sleep(0.5)
        print("Test bitti!")
    finally:
        servolari_sustur()
