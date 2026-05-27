# Инструкция по деплою

## Требования
- Python 3.11
- Yandex Cloud CLI
- Аккаунт Yandex Cloud

## Шаги

### 1. Клонируй репозиторий
git clone https://github.com/твой-username/chat-member-bot.git
cd chat-member-bot

### 2. Создай виртуальное окружение
python3.11 -m venv venv
source venv/bin/activate

### 3. Установи зависимости
pip install boto3==1.34.0 requests==2.31.0 openpyxl==3.1.2 --target ./

### 4.  Создай бакет в Object Storage
yc storage bucket create --name chat-bot-sessions

### 5. Создай сервисный аккаунт
yc iam service-account create --name chat-bot-sa

yc iam access-key create --service-account-name chat-bot-sa

### 6. Создай функцию
yc serverless function create --name chat-member-bot

### 7. Запакуй и задеплой
zip -r bot.zip bot.py requirements.txt six.py boto3/ botocore/ \
  certifi/ charset_normalizer/ dateutil/ idna/ jmespath/ \
  requests/ s3transfer/ urllib3/ openpyxl/ et_xmlfile/

yc storage s3 cp bot.zip s3://chat-bot-sessions/bot.zip

yc serverless function version create \
  --function-name chat-member-bot \
  --runtime python311 \
  --entrypoint bot.handler \
  --memory 256m \
  --execution-timeout 30s \
  --package-bucket-name chat-bot-sessions \
  --package-object-name bot.zip \
  --environment MESSENGER_BOT_TOKEN=xxx,AWS_ACCESS_KEY=xxx,AWS_SECRET_KEY=xxx,BUCKET_NAME=chat-bot-sessions

yc serverless function allow-unauthenticated-invoke chat-member-bot

### 8. Установи вебхук
curl -X POST \
  -H "Authorization: OAuth ВАШ_ТОКЕН_БОТА" \
  -H "Content-Type: application/json" \
  -d '{"webhook_url":"https://functions.yandexcloud.net/ID_ФУНКЦИИ"}' \
  'https://botapi.messenger.yandex.net/bot/v1/self/update/'
