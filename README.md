# Set0xLAB AudioCipher — ส่งข้อความลับผ่านคลื่นเสียง (Python + Tkinter)

โปรแกรมเดสก์ท็อป **Acoustic Data Modem** ส่งข้อความ (รองรับภาษาไทย UTF-8) ข้ามเครื่องด้วยคลื่นเสียง FSK โดย **ไม่ใช้ Wi-Fi / อินเทอร์เน็ต / Bluetooth** พร้อมเข้ารหัสผ่าน PBKDF2-HMAC-SHA256 + HMAC Tag และตรวจสอบความถูกต้องด้วย CRC-16/CCITT

**ผู้จัดทำ:** นายณัฐชนนท์ ใจแก้ว (`6822011662011`) — `zenux // Set0xLAB`

## ฟีเจอร์หลัก
- **ส่งข้อความเป็นเสียง (TX):** เล่นออกลำโพงสด หรือบันทึกเป็นไฟล์ `.wav`
- **2 โหมดความถี่:**
  - `Audible` (`1.4 / 2.2 kHz`) — ได้ยินเสียงบี๊บชัดเจน เหมาะสาธิตหน้าห้องเรียน
  - `Stealth` (`15.2 / 16.6 kHz`) — เสียงความถี่สูงเบา แทบไม่ได้ยิน
- **เข้ารหัสก่อนส่ง (Password Lock):** ใส่รหัสผ่านเพื่อเข้ารหัสข้อความก่อนแปลงเป็นเสียง (PBKDF2 + Stream Cipher + HMAC-SHA256)
- **รับและถอดรหัส (RX):** ถอดจากไฟล์ `.wav` ได้ทันที (Python ล้วน) หรือฟังสดจากไมโครโฟนเมื่อติดตั้ง `sounddevice + numpy`
- **ทดสอบวนลูป (Demo):** กดปุ่มเดียวเพื่อทดสอบเข้ารหัส → แปลงเป็นเสียง → ถอดรหัสกลับ พร้อมตรวจ CRC-16
- **Live Waveform & SQLite History:** กราฟคลื่นเสียงวิ่งสดและประวัติส่ง-รับเก็บใน `audiocipher.db`

## วิธีรัน
```bash
# รันได้ทันทีด้วย Python มาตรฐาน (โหมด WAV / ลำโพง)
python audiocipher.py

# หรือติดตั้งเพิ่มเพื่อเปิดใช้ไมโครโฟนสด
pip install -r requirements.txt
python audiocipher.py
```

## วิธีแปลงเป็นไฟล์ .exe (บน Windows)
ดับเบิลคลิกไฟล์ `build_exe.bat` → จะได้ไฟล์ `dist\Set0xLAB-AudioCipher.exe` (เปิดได้ทันทีโดยไม่ต้องมี Python)

หรือรันคำสั่งเอง:
```bash
pip install pyinstaller numpy sounddevice
pyinstaller --noconfirm --onefile --windowed --icon assets\audiocipher.ico --name Set0xLAB-AudioCipher audiocipher.py
```
