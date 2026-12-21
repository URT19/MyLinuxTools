# Isolated WARP & Shadowsocks-2022 Toolkit

**نسخه:** v2.3.0  
**فایل:** `ss2022_tester_v2_3_0.py`

ابزار کامل برای راه‌اندازی سرور Shadowsocks-2022 و SOCKS5 ایزوله با پشتیبانی از WARP، Tor، Psiphon، VLESS/VMess و روتینگ اختصاصی.

---

## قابلیت‌ها

| گزینه | توضیح |
|-------|--------|
| **1** | سرور موقت Shadowsocks-2022 + مانیتورینگ زنده ترافیک و دامنه‌ها |
| **2** | سرویس دائمی SOCKS5 ایزوله روی `127.0.0.1` (systemd) |
| **3** | تست سرعت کامل SOCKS5 (تا ۱ گیگابایت) |
| **4** | سرور دائمی Shadowsocks-2022 ایزوله (systemd) |

### حالت‌های خروجی (Outbound)
- Direct
- Cloudflare WARP
- Tor
- Psiphon
- VLESS / VMess (لینک Xray)
- Network Interface (مثلاً `wg0`)
- Split Routing (اینستاگرام و موزیک از طریق تونل، بقیه مستقیم)

### DNS پشتیبانی‌شده
- Cloudflare (`1.1.1.1`)
- Google (`8.8.8.8`)
- Quad9 (`9.9.9.9`)
- AdGuard (`94.140.14.14`)
- DNS دلخواه

---

## پیش‌نیازها

- سیستم‌عامل لینوکس (amd64 یا arm64)
- پایتون ۳
- دسترسی root برای گزینه‌های ۲ و ۴
- ابزارهای سیستمی: `curl`, `openssl`, `ip`

---

## نصب و اجرا

```bash
# دانلود فایل
curl -O https://raw.githubusercontent.com/URT19/MyLinuxTools/main/domain_analyzer/ss2022_tester_v2_3_0.py

# اجرا
sudo python3 ss2022_tester_v2_3_0.py
```

---

## راهنمای سریع استفاده

### ۱. سرور موقت Shadowsocks-2022
- پورت را وارد کنید (پیش‌فرض: `8448`)
- DNS و حالت خروجی را انتخاب کنید
- لینک `ss://` و QR Code نمایش داده می‌شود
- ترافیک زنده و دامنه‌ها مانیتور می‌شود
- با `Ctrl+C` متوقف و پاک‌سازی می‌شود

### ۲. SOCKS5 دائمی ایزوله
- فقط روی `127.0.0.1` گوش می‌دهد (امن)
- پیش‌فرض پورت: `33399`
- سرویس systemd: `isolated-warp-socks.service`
- مسیر فایل‌ها: `/opt/isolated-warp-socks`

### ۳. تست سرعت SOCKS5
- ابتدا گزینه ۲ را اجرا کرده باشید
- اندازه‌های تست: ۲۵ مگ تا ۱ گیگ
- مقایسه با سرعت مستقیم سرور امکان‌پذیر است

### ۴. سرور دائمی Shadowsocks-2022
- پورت پیش‌فرض: `8448`
- سرویس systemd: `isolated-ss2022.service`
- مسیر فایل‌ها: `/opt/isolated-ss2022`
- لینک و QR Code ذخیره و قابل بازیابی است

---

## مدیریت سرویس‌ها

```bash
# وضعیت
systemctl status isolated-warp-socks.service
systemctl status isolated-ss2022.service

# توقف / راه‌اندازی مجدد
systemctl stop isolated-ss2022.service
systemctl restart isolated-ss2022.service

# غیرفعال‌سازی
systemctl disable isolated-ss2022.service
```

---

## نکات مهم

- هسته اصلی از **sing-box** استفاده می‌کند و به‌صورت خودکار دانلود می‌شود.
- در حالت Tor و Psiphon فقط TCP پشتیبانی می‌شود (UDP مسدود است).
- در حالت Split Routing فقط دامنه‌های اینستاگرام و فیسبوک از تونل عبور می‌کنند.
- فایل‌های موقت در `/tmp` ساخته و پس از خروج پاک می‌شوند.
- برای نمایش QR Code وجود `qrencode` توصیه می‌شود (اختیاری).

---

## ساختار مسیرها

| مسیر | کاربرد |
|------|--------|
| `/opt/isolated-warp-socks` | فایل‌های سرویس SOCKS5 دائمی |
| `/opt/isolated-ss2022` | فایل‌های سرویس SS2022 دائمی |
| `/etc/systemd/system/isolated-warp-socks.service` | یونیت systemd SOCKS5 |
| `/etc/systemd/system/isolated-ss2022.service` | یونیت systemd SS2022 |

---

**توسعه‌دهنده:** URT19  
**ریپازیتوری:** [MyLinuxTools](https://github.com/URT19/MyLinuxTools)
```
