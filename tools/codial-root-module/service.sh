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

echo "$(date '+%d.%m %H:%M') ishga tushdi" > $LOG
n=0
while true; do
  if pm path $PKG >/dev/null 2>&1; then
    [ $((n % 60)) -eq 0 ] && setup              # har soatda (ilova yangilansa MIUI ruxsatlarni tiklaydi)
    pid=$(pidof $PKG)
    if [ -z "$pid" ]; then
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
