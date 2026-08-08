# INSANE Quiz Bot v13.0 — Render Deployment

Quiz HTML file se PDF + Telegram polls banane wala bot. Ab **Render pe free
deploy ho sakta hai**, aur poll batch ko beech me **pause / resume / stop**
kar sakte ho.

## Naya kya hai (v12 → v13)

- ⚠️ **Security fix**: Bot token ab code me hardcoded nahi hai — environment
  variable (`BOT_TOKEN`) se aata hai. (Purani file me token public tha —
  wo turant [@BotFather](https://t.me/BotFather) me `/revoke` karke naya
  token le lena, purana kabhi use mat karna.)
- ⏸️ **`/pause`** — chal rahe poll batch ko pause karo
- ▶️ **`/resume`** — pause ya stop kiye hue batch ko wahi se continue karo
- ⏹️ **`/stop`** — batch rok do (progress yaad rehta hai, baad me resume kar sakte ho)
- 🌐 Render Web Service ke liye built-in health-check server (free tier compatible)

---

## Render pe Deploy Karna

### Step 1: GitHub par push karo
Is poore folder (`bot.py`, `Dockerfile`, `requirements.txt`, `render.yaml`)
ko ek naya GitHub repo bana ke push kar do.

### Step 2: Render pe naya Web Service banao
1. [render.com](https://render.com) pe account banao/login karo
2. **New +** → **Web Service**
3. Apna GitHub repo connect karo
4. Render `render.yaml` ko khud detect kar lega (ya manually ye set karo):
   - **Environment**: `Docker`
   - **Plan**: `Free`
5. **Environment Variables** me add karo:
   - `BOT_TOKEN` = apna Telegram bot token (BotFather se)
6. **Create Web Service** pe click karo

Render build karega (Dockerfile se, isme WeasyPrint ke system dependencies
+ Hindi font automatically install ho jayenge) aur deploy kar dega.

### Step 3: Verify
Render dashboard me "Logs" tab me dekho — `Bot is running!` dikhna chahiye.
Telegram pe bot ko `/start` bhejo.

> **Free tier note**: Render ka free Web Service kuch der inactive rehne
> par "spin down" ho sakta hai aur agli request pe restart hone me thoda
> time lagta hai. Health-check server isko minimize karta hai, lekin agar
> bot lambe samay tak bilkul use na ho to occasional restart ho sakta hai —
> is se koi permanent data loss nahi hota, bas thodi der ka delay hota hai.
> Agar ye acceptable nahi hai, Render ka paid "Starter" plan (~$7/month)
> use karo jismein spin-down nahi hota.

---

## Commands

| Command | Kaam |
|---|---|
| `/start` | Bot intro |
| `/help` | Instructions |
| `/status` | Bot health + current poll batch status |
| (HTML file bhejo) | PDF banata hai (answers ke saath) |
| `/poll` | Saare questions ke polls banana shuru karta hai |
| `/pause` | Chal rahe poll batch ko pause karo |
| `/resume` | Paused/stopped batch ko wahi se continue karo |
| `/stop` | Batch rok do (progress safe rehta hai) |
| `/pollconfirm` | Group chat me poll flood confirm karne ke liye |

### Pause / Resume / Stop kaise kaam karta hai

- `/poll` chalane ke baad, jab tak sab poll bhej nahi diye jaate, koi bhi
  time pe `/pause` bhej sakte ho — turant ruk jayega.
- `/resume` se wahi se continue hoga jaha rukha tha (koi question dobara
  nahi bhejega, koi skip nahi hoga).
- `/stop` bhi progress bachata hai — `/stop` ke baad bhi `/resume` se
  continue kar sakte ho. Agar poora naya batch chahiye to seedha `/poll`
  phir se bhejo.
- **Note**: ye progress sirf tab tak yaad rehta hai jab tak bot process
  chal rahi hai. Agar Render pe bot restart ho jaye (deploy, crash, ya
  free-tier spin-down ke baad), progress reset ho jayega — us case me
  `/poll` se naya batch shuru karna hoga.

---

## Local Testing (Render pe daalne se pehle)

```bash
pip install python-telegram-bot==21.4 weasyprint==62.3
export BOT_TOKEN="apna-token"
python bot.py
```

WeasyPrint ko local machine par bhi system libraries chahiye
(Ubuntu/Debian):
```bash
sudo apt-get install -y libpango-1.0-0 libpangocairo-1.0-0 libcairo2 \
  libgdk-pixbuf2.0-0 fonts-freefont-ttf fonts-noto-core
```
Docker se deploy karoge to ye sab automatically ho jayega, alag se karne
ki zaroorat nahi.
