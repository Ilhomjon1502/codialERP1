#!/system/bin/sh
# Codial (2026-12-08): qabul telefonida uz.codial.calls doim ishlab tursin. Magisk har yuklanishda root bilan ishga tushiradi.
# Ilova qo'ng'iroqlar/SMS/yozuvlarni ERP'ga yuboradi; MIUI fonda o'chirib qo'ysa, shu yerdan qayta yoqiladi.
PKG=uz.codial.calls
LOG=/data/local/tmp/codial_keepalive.log

until [ "$(getprop sys.boot_completed)" = "1" ]; do sleep 5; done
sleep 30

setup() {
  appops set $PKG 10008 allow 2>/dev/null   # MIUI: fonda avtomatik ishga tushirish
  appops set $PKG 10021 allow 2>/dev/null   # MIUI: fonda oyna ochish (qo'ng'iroq ekrani)
  appops set $PKG 10020 allow 2>/dev/null   # MIUI: qulf ekrani ustida ko'rsatish (12.15 da «ignore» edi — qulf ustida qo'ng'iroq ekrani chiqmasdi)
  appops set $PKG 10017 allow 2>/dev/null   # MIUI: «ask» holatida edi (Google Phone'da allow)
  appops set $PKG 10002 allow 2>/dev/null
  cmd appops set $PKG RUN_ANY_IN_BACKGROUND allow 2>/dev/null
  cmd appops set $PKG RUN_IN_BACKGROUND allow 2>/dev/null
  cmd appops set $PKG SYSTEM_ALERT_WINDOW allow 2>/dev/null
  dumpsys deviceidle whitelist +$PKG >/dev/null 2>&1
  # 2026-12-15: asosiy qo'ng'iroq ilovasi Codial bo'lsin (14.12 qayta yuklanishdan keyin Google Phone'ga qaytib qolgan edi).
  # O'chirish (Google Phone'ga qaytish): touch /data/local/tmp/codial_no_dialer
  if [ ! -f /data/local/tmp/codial_no_dialer ] && ! dumpsys role | grep -A1 'name=android.app.role.DIALER' | grep -q "holders=$PKG\$"; then
    cmd role add-role-holder --user 0 android.app.role.DIALER $PKG 0 >/dev/null 2>&1 \
      && echo "$(date '+%d.%m %H:%M') asosiy qo'ng'iroq ilovasi qaytarildi" >> $LOG
  fi
}

# 2026-12-26: MIUI «So'nggi ilovalar»dagi tozalash tugmasi (OneKeyClean) ilovani o'chirardi — ro'yxatda qulflaymiz (🔒).
lock_recents() {
  cur=$(settings get system locked_apps)
  case "$cur" in
    *"\"$PKG\""*) return ;;
    *'{"u":0,"pkgs":['*) new=$(echo "$cur" | sed "s/{\"u\":0,\"pkgs\":\[/&\"$PKG\",/; s/,\]/]/") ;;
    *) new="[{\"u\":0,\"pkgs\":[\"$PKG\"]}]" ;;
  esac
  settings put system locked_apps "$new" && echo "$(date '+%d.%m %H:%M') so'nggi ilovalarda qulflandi" >> $LOG
}

echo "$(date '+%d.%m %H:%M') ishga tushdi" > $LOG
n=0
while true; do
  if pm path $PKG >/dev/null 2>&1; then
    # har soatda, yoki MIUI avtozapuskni o'chirgan bo'lsa darhol (ilova yangilansa u ruxsatlarni o'chiradi)
    if [ $((n % 60)) -eq 0 ] || ! appops get $PKG 10008 | grep -q allow || ! appops get $PKG 10020 | grep -q allow; then setup; lock_recents; fi
    pid=$(pidof $PKG)
    # jarayon tirik, lekin xizmat o'chgan bo'lishi mumkin (25.12: MiuiMemoryService o'chirgan, SMS navbati 14 daqiqa so'ralmagan)
    if [ -z "$pid" ] || ! dumpsys activity services $PKG/.CallService | grep -q ServiceRecord; then
      setup                                     # ilova yangilangan/qayta o'rnatilgan bo'lishi mumkin — MIUI ruxsatlarni tiklagan (15.12: 10020 yana «ignore» bo'lib qoldi)
      am start-foreground-service -n $PKG/.CallService >/dev/null 2>&1
      echo "$(date '+%d.%m %H:%M') qayta yoqildi" >> $LOG
      sleep 5
      pid=$(pidof $PKG)
    fi
    for p in $pid; do echo -800 > /proc/$p/oom_score_adj 2>/dev/null; done
  fi
  n=$((n + 1))
  sleep 60
done
