# Movie Bot – Phase 1

Is phase mein kya hota hai:
`/post Movie | Year` → license check → userbot "movie wala" group mein search → 480p/720p/1080p chunna → files VideoToolTeraBot ko forward (koi download nahi) → TeraBox links → @movies0Group mein post (banner ke saath) → @moviesxindex mein index update → tumhe report.

> Ye bot king repo ki **usi Railway service** mein scraper aur claimer ke saath chalta hai.
> Iske variables `MB_` se shuru hote hain, taaki claimer ke `BOT_TOKEN`, `API_ID`, `API_HASH` aur
> scraper ke `MONGO_URI`, `DB_NAME` se takraav na ho.
>
> **Variables sirf ek baar.** Pehli deploy mein saare `MB_` variables daalo, bot unhe MongoDB mein
> encrypted save kar leta hai. Uske baad (naya Railway account, naya host, redeploy) sirf
> **`MB_MONGO_URI`** chahiye, baaki sab MongoDB se khud aa jaata hai. Koi value badalni ho to
> Variables mein naya value daal do, wahi chalega aur save bhi ho jayega.
> `MB_MONGO_URI` set nahi hai to moviebot band rehta hai aur baaki dono pe koi asar nahi.

## 1. Pehle ye taiyaar karo (Railway Variables mein naam ke aage `MB_` lagana)

| Cheez | Kahan se |
|---|---|
| `API_ID`, `API_HASH` | my.telegram.org → API development tools (userbot wale account se login) |
| `BOT_TOKEN` | @BotFather → /newbot (ye control bot hai) |
| `OWNER_ID` | Tumhara apna Telegram user ID (@userinfobot se) |
| `MONGO_URI` | MongoDB Atlas → free cluster → Connect → Drivers |
| `TMDB_API_KEY` | themoviedb.org → Settings → API |
| `SEARCH_GROUP` | "movie wala" group ka username, ya uska ID (jaise `-100123...`) |

## 2. Userbot session (variable mein nahi, bot chat mein)

Bot start hote hi tumhe "📂 SESSION NEEDED" bhejega. Usi chat mein bhej do:
- userbot account ki `.session` file (Pyrogram ya Telethon, dono chalegi), ya
- Pyrogram session string (text).

Bot use check karega, MongoDB mein encrypted save karega aur tumhara message delete kar dega.
"✅ Userbot connected" aate hi kaam shuru. Redeploy pe dobara nahi maangega.
Session badalna ho to `/session` bhejo.
Session string chahiye to apne phone/PC pe `python gen_session.py` chala sakte ho.

⚠️ Session = poora account. Kisi aur ko kabhi mat dena.

## 3. Telegram setup

1. **Userbot account** (VideoToolTeraBot wala):
   - "movie wala" group ka member ho
   - Tumhare movie bot ko PM mein `/start` kar chuka ho
   - VideoToolTeraBot ko `/start` kar chuka ho
2. **Control bot** ko **@movies0Group** aur **@moviesxindex** dono mein admin banao: post, edit aur pin ki permission ke saath.
3. Tum khud control bot ko `/start` bhejo, taaki wo tumhe message kar sake.

## 4. Railway pe chalana

1. Existing king service ke **Variables** mein `moviebot/.env.example` ki saari `MB_` keys aur values daalo.
   `MB_MONGO_URI` wahi cluster ho sakta hai, bas `MB_DB_NAME=moviebot` rakhna (anime ka `animedb` alag rahega).
2. Variables save hote hi service redeploy hogi. Logs mein `[moviebot]` wali lines dikhengi.
3. Bot tumhe "✅ Bot is online" bhejega.
4. Moviebot band karna ho to `MB_MONGO_URI` hata do. Scraper aur claimer chalte rahenge.

## Auto Picker (khud se chalta hai)

Har 3 ghante (`MB_AUTO_INTERVAL_MIN`) bot TMDB se duniya bhar ki (har desh, har bhasha) trending,
popular, theatre mein chal rahi, aane wali movies aur abhi chal rahi series dekhta hai. Har title ko 0–100 score milta hai.
Top 3 (`MB_AUTO_PER_RUN`) naye titles khud queue mein jaate hain:
- Tumhare bot mein mil gaya → apne aap post + index.
- Nahi mila → tumhe "📥 NEED THIS" aata hai. File daal ke ✅ Added dabao, ya ⏭ Skip.
- Ek title 3 din (`MB_AUTO_RETRY_DAYS`) tak dobara try nahi hota.
`MB_TMDB_API_KEY` zaroori hai. `/auto off` se band, `/autonow` se abhi chalao.

## 5. Commands (control bot ko PM mein)

```
/setupindex                         – index channel mein pinned list banata hai (pehli baar)
/auto on|off                        – Auto Picker chalu/band
/autonow                            – abhi trending check karo
/skip Title                         – ye title kabhi auto mat uthao
/post Wajood | 1998                 – manual post (zaroorat ho to)
/series Series Name | 2025 | 2      – series ka season post karo
/status                             – kitne posts, queue mein kitne
```
Movie na mile ya link na aaye to bot 🔁 Retry / ⏭ Skip ke saath message bhejega.

## 6. Kuch zaroori baatein

- License check default mein band hai (`MB_LICENSE_CHECK=off`). `/post` seedha search karta hai.
  Kabhi list wala check chahiye ho to `MB_LICENSE_CHECK=on` karke `/addlicense` use kar sakte ho.
- Ek movie pe 3–8 minute lag sakte hain (TeraBox upload ka time). Jobs ek-ek karke chalti hain.
- Agar movie bot ki files "protected" hain to forward nahi hongi. Tab bot error bhejega.
- Telegram FloodWait aaye to bot khud ruk ke dobara try karta hai.
- `requirements.txt` mein versions fix nahi kiye hain. Agar kabhi install pe error aaye to error message mujhe bhejna.

## Phase 2 (agla)

Auto Picker (khud trending dhundhna, "NEED THIS" alerts), daily report, reel pe "Post 52" tag, aur Instagram/YouTube auto-posting.
