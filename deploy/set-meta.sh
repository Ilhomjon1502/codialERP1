#!/bin/bash
# Codial ERP: Meta (Instagram/Facebook) API tokenini sozlash.
# Ishga tushirish (serverda):  bash /srv/codial-test/deploy/set-meta.sh
# Token ekranda ko'rinmaydi va faqat deploy/.env ga yoziladi (chatga yoki git'ga tushmaydi).
# App ID va App Secret ixtiyoriy: bo'lsa tokenning muddati va ruxsatlari aniq ko'rinadi (Enter — o'tkazib yuborish).
set -e
cd "$(dirname "$0")"
read -r -s -p "Meta access token (qo'ying va Enter, ekranda ko'rinmaydi): " T
echo
T=$(echo "$T" | tr -d ' \r\n')
echo "$T" | grep -Eq '^[A-Za-z0-9._|-]{30,}$' || { echo "Token ko'rinishi noto'g'ri. To'xtatildi."; exit 1; }
read -r -p "Meta App ID (ixtiyoriy, Enter): " AID
AID=$(echo "$AID" | tr -d ' \r\n')
SEC=""
if [ -n "$AID" ]; then
  echo "$AID" | grep -Eq '^[0-9]{8,}$' || { echo "App ID faqat raqamlardan iborat bo'ladi. To'xtatildi."; exit 1; }
  read -r -s -p "Meta App Secret (ekranda ko'rinmaydi): " SEC
  echo
  SEC=$(echo "$SEC" | tr -d ' \r\n')
fi
sed -i '/^META_ACCESS_TOKEN=/d;/^META_APP_ID=/d;/^META_APP_SECRET=/d' .env
{ echo "META_ACCESS_TOKEN=$T"; [ -n "$AID" ] && echo "META_APP_ID=$AID"; [ -n "$SEC" ] && echo "META_APP_SECRET=$SEC"; } >> .env
chmod 600 .env
docker compose --env-file .env up -d web > /dev/null 2>&1
sleep 8
echo "Token saqlandi. Tekshiruv:"
docker compose --env-file .env exec -T web python manage.py meta_check < /dev/null || {
  echo "Tekshiruv xato berdi: yuqoridagi xabarni o'qing."; exit 1; }
