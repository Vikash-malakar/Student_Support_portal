# Cybrom Portal - Django Backend

## A) Apne computer par chalana (Windows)

Is folder ke andar CMD / PowerShell kholein:

```bash
py -m venv venv
venv\Scripts\activate
python -m pip install -r requirements.txt
```

**`.env` aur data:** apni purani `.env` aur `db.sqlite3` file is folder me copy kar dein
(pehle `db.sqlite3` ka ek backup rakh lein). Purani nahi chahiye to `copy .env.example .env`.

```bash
python manage.py migrate
python manage.py seed_departments
python manage.py ensure_admin         (neeche 'Fixed admin' dekhein)
python manage.py runserver
```

| Kya | Address |
|---|---|
| API | http://127.0.0.1:8000/api/ |
| Health check | http://127.0.0.1:8000/api/health/ |
| Django admin | http://127.0.0.1:8000/django-admin/ |

- `migrate` aapke purane superuser ko apne aap **ADMIN** role de deta hai.
- Admin password bhool gaye: `python manage.py changepassword aapki@email.com`
- Gmail khaali chhodne par (aur `DJANGO_DEBUG=True`) OTP terminal me print hota hai.
- Tests: `python manage.py test core`

**404 aa raha ho** (`Not Found: /api/auth/login/`) to check karein ki `runserver` isi folder
se chal raha hai, aur port 8000 par koi doosra purana server band hai.

### Fixed admin (aapka Gmail)

`.env` me ye do lines likhein:

```env
ADMIN_EMAIL=aapki@gmail.com
ADMIN_PASSWORD="ek-lamba-naya-password"
```

Phir `python manage.py ensure_admin` chalayein. Isi email aur password se login hoga.

- Ye password portal ka hai. Gmail ka password ya App Password yahan na likhein.
- Password badalna ho: `.env` me naya likhein, phir `python manage.py ensure_admin --reset-password`
- Admin galti se disable ho jaye to `python manage.py ensure_admin` use wapas chalu kar deta hai.

**Admin kya kar sakta hai**

| Kaam | API |
|---|---|
| Staff add / list | `POST` / `GET /api/admin/staff/` |
| Staff chalu / band | `PATCH /api/admin/staff/<id>/toggle/` |
| Department wali saari queries | `GET /api/admin/queries/` |
| Director wali (private) queries | `GET /api/admin/director-queries/` |
| Kisi bhi query ka reply | `POST /api/admin/queries/<ticket_id>/reply/` |

## B) Hosting: PythonAnywhere (is project ke liye sabse aasaan)

SQLite aur uploaded files yahan save rehte hain. `USERNAME` ki jagah apna username likhein.

1. pythonanywhere.com par account banayein. **Files** tab me zip upload karein.
2. **Consoles -> Bash** me:

```bash
unzip cybrom_backend_fixed.zip
cd cybrom_backend
mkvirtualenv --python=/usr/bin/python3.12 cybrom
pip install -r requirements.txt
python -c "import secrets; print(secrets.token_urlsafe(50))"
nano .env
```

3. `.env` me ye likhein (secret key wahi jo upar print hui):

```env
DJANGO_DEBUG=False
DJANGO_SECRET_KEY=yahan-lambi-secret-key
DJANGO_ALLOWED_HOSTS=USERNAME.pythonanywhere.com
FRONTEND_URL=https://aapka-frontend-domain.com
EMAIL_HOST_USER=aapki@gmail.com
EMAIL_HOST_PASSWORD=google-app-password
DEFAULT_FROM_EMAIL=aapki@gmail.com
ADMIN_EMAIL=aapki@gmail.com
ADMIN_PASSWORD="ek-lamba-naya-password"
```

4. Phir:

```bash
python manage.py migrate
python manage.py collectstatic --noinput
python manage.py seed_departments
python manage.py ensure_admin
```

5. **Web** tab -> *Add a new web app* -> **Manual configuration** -> wahi Python version.
   - Source code: `/home/USERNAME/cybrom_backend`
   - Virtualenv: `/home/USERNAME/.virtualenvs/cybrom`
6. Web tab me **WSGI configuration file** kholein, sab hata kar ye likhein:

```python
import sys
sys.path.insert(0, "/home/USERNAME/cybrom_backend")
from config.wsgi import application
```

7. **Reload** dabayein. Check: `https://USERNAME.pythonanywhere.com/api/health/`
8. Frontend `.env`: `VITE_API_BASE_URL=https://USERNAME.pythonanywhere.com/api`
   (phir frontend dobara build/deploy karein).

Dhyan dein:
- `/media/` ko static files me map **mat** karein, attachments private hain.
- Free account me web app ko time-time par Web tab se extend karna padta hai.
- Gmail OTP deploy ke baad ek baar test karein. Fail ho to Django admin -> *Email logs* me wajah dikhegi.

## C) Doosri hosting (Render / Railway / VPS)

- Build command: `./build.sh`
- Start command: `gunicorn config.wsgi:application`
- Environment variables: upar wali `.env` wali values, aur `DATABASE_URL` (PostgreSQL).
- **Render ke free plan par SMTP port 587 band hai**, isliye Gmail OTP wahan nahi jayega.
- Jin hosting ki disk restart par saaf ho jati hai, wahan SQLite aur uploads gayab ho jayenge.
  PostgreSQL aur persistent disk (`MEDIA_ROOT`) use karein.

## D) Frontend me zaroori change

**1. OTP token** - complaint submit karte waqt bhejna zaroori hai, warna 403 aayega:

```js
// verify-otp ke baad
const res = await api.post("/queries/verify-otp/", { email, otp });
const token = res.data.verification_token;

// submit karte waqt
await api.post("/queries/", payload, {
  headers: { "X-Email-Verification-Token": token },
});
```

**2. Login 30 minute ke baad** - naya access token lene ke liye:

```
POST /api/auth/refresh/   { "refresh": "..." }
-> { "access": "...", "refresh": "..." }   (dono naye save karein)
```

## E) Security

- `.env` aur `db.sqlite3` kabhi GitHub par ya kisi ko na bhejein.
- Agar `.env` kisi ke saath share hui hai to Google account me purana App Password
  delete karke naya banayein.
- Ticket ID jiske paas hai wo complaint dekh sakta hai (student details ke saath),
  isliye ticket ID private rakhein.

## F) Google Sheets Sync (optional)

Jab koi naya complaint kisi department me submit hota hai, wo database ke sath-sath
usi department ke Google Sheet me bhi ek naye row ki tarah apne aap add ho jata hai.
Yeh poori tarah optional hai — na karo to portal waise hi chalta rahega.

**Setup (ek baar):**

1. [Google Cloud Console](https://console.cloud.google.com/) me ek naya project banayein
   (ya purana use karein), aur **Google Sheets API** ko enable karein.
2. **IAM & Admin -> Service Accounts -> Create Service Account** se ek service
   account banayein. Koi role dene ki zaroorat nahi.
3. Us service account ke **Keys -> Add Key -> Create new key -> JSON** se ek
   JSON file download karein.
4. Us poori JSON file ka content copy karke `.env` me ek hi line me paste karein:
   ```
   GOOGLE_SERVICE_ACCOUNT_JSON={"type": "service_account", "project_id": "...", ...}
   ```
5. JSON file ke andar jo `"client_email"` hai (jaise
   `xyz@my-project.iam.gserviceaccount.com`), usko copy karein.
6. Jis Google Sheet me us department ka data jana hai, usko open karke
   **Share** button se wahi email ko **Editor** access dein. (Yeh sabse zaroori
   step hai — isके bina sync fail ho jayega.)
7. Admin Dashboard -> Departments me, us department ke card me "Google Sheet
   sync" box me sheet ka link paste karke Save dabayein.

Bas itna karne ke baad, usi department me jo bhi nayi complaint aayegi, wo
Sheet me ek nayi row ki tarah apne aap add ho jayegi (pehli baar header row
bhi apne aap ban jati hai).

**Confidential Directorate queries** (jinka koi department nahi hota) ke liye
alag se `.env` me `DIRECTOR_GOOGLE_SHEET_ID` set kar sakte hain.

**Agar sync fail ho jaye** (galat sheet share, internet issue, etc.) to complaint
submission par koi asar nahi padta — complaint database me save ho jati hai,
bas us ek complaint ka row sheet me nahi jata. Server logs me iska reason
dikh jayega (`Could not sync complaint ... to its Google Sheet`).
