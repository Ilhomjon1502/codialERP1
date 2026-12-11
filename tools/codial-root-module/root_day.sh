#!/usr/bin/env bash
# Qabul telefonini root qilish kuni — bosqichlar (Git Bash, kompyuterda). Har bosqich alohida: bash root_day.sh <bosqich>
# Fayllar: D:\wibecoding\tools_root (boot.img, Magisk-v30.7.apk, Codial-telefon-6.0.apk, codial-keepalive.zip).
# DIQQAT: «Unlock» (2-bosqich) telefonni butunlay tozalaydi — faqat buyurtmachining aniq roziligi bilan.
set -u
export MSYS_NO_PATHCONV=1
SDK="/c/Users/Surface PC/AppData/Local/Android/Sdk/platform-tools"
ADB="$SDK/adb.exe"; FB="$SDK/fastboot.exe"
T='D:\wibecoding\tools_root'
TU=/d/wibecoding/tools_root

case "${1:-}" in
  check)  # 1. Telefon tayyormi
    "$ADB" devices
    "$ADB" shell 'for p in ro.build.version.incremental ro.boot.flash.locked sys.oem_unlock_allowed; do echo "$p=$(getprop $p)"; done'
    "$ADB" shell dumpsys battery | grep level
    ;;
  fastboot)  # 2. Fastboot rejimiga (Mi Unlock dasturi shu holatda «Unlock» qiladi)
    "$ADB" reboot bootloader; sleep 15; "$FB" devices; "$FB" getvar unlocked
    ;;
  patch)  # 3. Tozalangan telefon sozlangach (USB nosozliklarni tuzatish yoqilgan): boot.img'ni Magisk bilan telefonning o'zida yamash
    "$ADB" install -r "$T\\magisk\\Magisk-v30.7.apk"
    rm -rf "$TU/mg" && mkdir -p "$TU/mg" && (cd "$TU/mg" && unzip -q -o ../magisk/Magisk-v30.7.apk 'lib/arm64-v8a/*' 'assets/*')
    W=/data/local/tmp/mg
    "$ADB" shell "rm -rf $W; mkdir -p $W"
    for f in "$TU"/mg/lib/arm64-v8a/*.so; do n=$(basename "$f" .so); n=${n#lib}; "$ADB" push "$(cygpath -w "$f")" "$W/$n" >/dev/null; done
    for f in boot_patch.sh util_functions.sh stub.apk; do "$ADB" push "$T\\mg\\assets\\$f" "$W/$f" >/dev/null; done
    "$ADB" push "$T\\boot.img" "$W/boot.img" >/dev/null
    # Bayroqlar shart: boot_patch.sh to'g'ridan-to'g'ri chaqirilsa hammasi false bo'ladi. Redmi Note 8 (ginkgo, MIUI 12.5): system-as-root,
    # / = /dev/root (legacy SAR — LEGACYSAR'siz kernel ramdisk'ni o'qimaydi, root chiqmaydi), data shifrlangan (Magisk ilovasi ham shularni qo'yadi).
    "$ADB" shell "cd $W && chmod 755 * && KEEPVERITY=true KEEPFORCEENCRYPT=true LEGACYSAR=true ./busybox sh boot_patch.sh $W/boot.img 2>&1" | tail -30
    "$ADB" pull "$W/new-boot.img" "$T\\magisk_patched_boot.img"
    ls -l "$TU/magisk_patched_boot.img"
    ;;
  flash)  # 4. Yamalgan boot'ni yozish (yuklovchi ochilgan bo'lishi shart)
    "$ADB" reboot bootloader; sleep 15
    "$FB" getvar unlocked
    "$FB" flash boot "$T\\magisk_patched_boot.img" && "$FB" reboot
    ;;
  unbrick)  # Yuklanmay qolsa: asl boot'ni qaytarish (telefon fastboot rejimida)
    "$FB" flash boot "$T\\boot.img" && "$FB" reboot
    ;;
  apps)  # 5. Root bor — Codial 6.0, doimiy ishlash moduli va ruxsatlar (Magisk so'raganda telefonda «Ruxsat»)
    "$ADB" shell su -c id
    # MIUI «USB orqali o'rnatish»ni qayta yuklashdan keyin ham to'sadi (INSTALL_FAILED_USER_RESTRICTED) — root bilan o'rnatamiz
    "$ADB" push "$T\\Codial-telefon-6.0.apk" /data/local/tmp/codial.apk >/dev/null
    "$ADB" shell su -c 'pm install -r -i com.android.vending /data/local/tmp/codial.apk'
    "$ADB" push "$T\\codial-keepalive.zip" /sdcard/Download/codial-keepalive.zip
    "$ADB" shell su -c "magisk --install-module /sdcard/Download/codial-keepalive.zip"
    P=uz.codial.calls
    for perm in READ_CALL_LOG READ_PHONE_STATE READ_CONTACTS CALL_PHONE SEND_SMS READ_SMS RECEIVE_SMS POST_NOTIFICATIONS RECORD_AUDIO; do
      "$ADB" shell pm grant $P android.permission.$perm 2>/dev/null
    done
    "$ADB" shell su -c "cmd role add-role-holder android.app.role.DIALER $P 0"
    # adb shell + su -c orqali qavslar buziladi — kichik skript bilan
    printf '%s\n' 'U=$(stat -c %u /data/data/uz.codial.calls)' \
      'magisk --sqlite "REPLACE INTO policies (uid,policy,until,logging,notification) VALUES($U,2,0,1,1)"' > "$TU/policy.sh"
    "$ADB" push "$T\\policy.sh" /data/local/tmp/policy.sh >/dev/null
    "$ADB" shell su -c 'sh /data/local/tmp/policy.sh'
    echo "Endi telefonda: Codial ilovasini ochib ERP kodi bilan ulang, yozuv papkasini tanlang, so'ng: adb reboot"
    ;;
  verify)  # 6. Qayta yuklashdan keyin tekshiruv
    "$ADB" shell su -c 'cat /data/local/tmp/codial_keepalive.log; pidof uz.codial.calls; cat /proc/$(pidof uz.codial.calls)/oom_score_adj'
    "$ADB" shell dumpsys role | grep -A3 'android.app.role.DIALER' | grep holders
    ;;
  *) echo "bosqichlar: check | fastboot | patch | flash | unbrick | apps | verify" ;;
esac
