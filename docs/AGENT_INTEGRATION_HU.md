# YouTube Downloader 1.5.12 – AI-ügynökök és külső programok csatlakoztatása

### Saját privát videó mentése az eredeti fájlból

A profilhoz tartozó állapotot a `YTDownloader.exe account status --profile editor --json` paranccsal vagy a `ytd_account_status` eszközzel kérdezd le. A `data.private_originals` mezőben az `enable_export` azt jelenti, hogy a csatorna kapcsolódott, de az exportot még jóvá kell hagyni. Az `allow_client` a kliens engedélyezését kéri. A `renew` és a `review_access` esetén nyisd meg a profil beállításait. A saját eredeti videó letöltését a `ready` állapot jelzi. A Google jóváhagyását a tulajdonos végzi.

A Windows-alkalmazás önállóan működik. A használatához nincs szükség Codexre, AI-asszisztensre vagy AI-előfizetésre.

1. Válaszd a feltöltő csatornához kapcsolt személyes profilt, és illeszd be egy saját privát videód linkjét. A **Check download** csak a csatorna engedélyét használja. Megmutatja az eredeti felbontást, ha az adat elérhető. Ekkor még nem indul export.
2. Válassz **Video + audio** vagy **Video only** módot, MP4 vagy MKV formátumot, felbontási korlátot és célmappát. Kattints a **Download video** gombra. Ha megjelenik az **Enable private originals** kérés, a Chrome-ban ugyanazzal a Google-fiókkal hagyd jóvá a külön Google Data Portability engedélyt, amellyel a csatornát kapcsoltad. A letöltés jóváhagyás után automatikusan folytatódik.
3. Az engedélyt előre is megadhatod a **Settings → YouTube** lapon. Jóváhagyás előtt nézd meg, milyen időtartamot kínál a Google. Lejárat után itt újíthatod meg a kapcsolatot. Ha a Google meghíváshoz köti a belépést, meghívott fiókot válassz. A CLI és az MCP használatát külön-külön engedélyezd a beállításokban.

**Vegyes lista.** Összekapcsolt csatornával nyilvános videókat és saját privát feltöltéseket együtt is megadhatsz. A program indítás előtt ellenőrzi, mely privát videók tartoznak a csatornához. Ha szükséges, egyszer kér engedélyt a privát eredetikhez, majd automatikusan elindítja a megadott listát. Érvényes engedéllyel egyetlen linknél és vegyes listánál is újabb bejelentkezés nélkül menti a Google által elérhetővé tett, azonosított eredetit. Más csatorna privát videójának hibája mellett a többi letöltés folytatódhat. Az engedély nem ad nézői hozzáférést korhatáros nyilvános videókhoz.

A megfelelő engedélyekkel a CLI `download` parancsában ismételd meg a `--url` kapcsolót, MCP-n pedig a `ytd_download_batch` műveletnek add át az `urls` listát.

A Google a szerverén **az összes privát feltöltésedből** készíthet archívumot. Ez időbe telhet. Az alkalmazás beolvassa a fájljegyzéket, és csak a linkhez tartozó videófájlt tölti le. Ha a fájlt nem lehet egyértelműen azonosítani vagy külön lekérni, az átvitel leáll. A mentés eredményét a feladat állapotánál ellenőrizd.

A program a megadott felső határon belül elérhető legnagyobb felbontást menti. Csak a korlát felett csökkenti a felbontást, kisebb képet sosem nagyít fel. Ha a forrásnál nagyobb pontos felbontást kérsz, a program hibát jelez. A **Video + audio** megőrzi az eredeti hangot, ha van. Az igazoltan néma videót figyelmeztetéssel, hang nélkül menti. Ha kötelezően kértél egy hiányzó hangsávot, a mentés leáll. Hiányzó opcionális feliratnál a videó részleges eredményként menthető.

Kapcsolt csatornánál a **Download my upload** gomb rejtve marad. A kézi Studio-mentést olyan személyes Windows-profilban érheted el, amelyhez nincs csatorna kapcsolva.

A CLI-ben a szokásos `download` művelethez add meg a `--url URL --profile editor --require-account --output DIRECTORY` kapcsolókat. MCP-ben a `ytd_download` kérésben az `url`, az `output`, a `profile: "editor"` és a `require_account: true` mezőket használd. A példában szereplő profilt, linket és abszolút célmappát cseréld a jóváhagyott értékekre. Hagyd meg az alapértelmezett videó és hang módot. A feladat azonosítójával kövesd az állapotot. Hozzáférési hibánál várd meg, amíg a felhasználó engedélyezi vagy megújítja a kapcsolatot az alkalmazásban.

A kézi Studio-másolatot a Windows-alkalmazásban kérheted. Válassz csatorna nélküli személyes profilt, illessz be egy linket, és kattints a mellette lévő **Download my upload** gombra. A CLI és az MCP nem vezérli a YouTube Studiót.

[English guide](AGENT_INTEGRATION.md) · [Kliensminta](../examples/agent-stdio.json) · [Műveletek](#operations) · [Hibák](#errors)

Ha egyszerre egy feladatot küldesz egy saját programból, indulj a **parancssorral**. Ha az AI-kliensed helyi programot tud elindítani, és magától meg tudja kérdezni, milyen műveletek érhetők el, használd az **MCP** módot. A beállításokat ugyanaz a helyi alkalmazás kezeli. Nyilvános videóhoz elég a vendégmód.

**Feladatot adnál az asszisztensednek?** A **Guides → AI command** oldalon a **Show AI file** kijelöli az angol [AI_COMMAND.md](AI_COMMAND.md) fájlt a Fájlkezelőben. Csatold a beszélgetéshez, vagy a **Copy AI file** gombbal másold át a teljes szövegét. Írd mellé a feladatot a saját szavaiddal. A **Copy AI instructions** a helyi indítóparancsot és az útmutatók elérési útját is bemásolja. Ezeket csak megbízható helyi asszisztenssel oszd meg. Ha az asszisztens nem fér hozzá a gépedhez, a végrehajtáshoz szükséges lépéseket tudja előkészíteni.

A telepített programban a **Guides → AI & commands** alatt találod ezt az útmutatót. A 8. fejezet minden parancssori művelet mellett megadja a hozzá tartozó MCP-eszközt. Az **Examples** megnyitja a mintákat, a **Copy MCP config** a kliens beállításait másolja a vágólapra. A feladatkezelésről, az adattárolásról és a kód felépítéséről az angol [fejlesztői útmutatóban](TECHNICAL_GUIDE.md) olvashatsz. A grafikus felület használatát a [felhasználói útmutató](USER_GUIDE_HU.md) mutatja be.

## 1. Telepítés és próba

Futtasd a **YouTube-Downloader-Setup.exe** telepítőt azzal a Windows-felhasználóval, aki a klienst is futtatja. Utána helyi PowerShellben ellenőrizd az alkalmazást. A mintában a program a Videók könyvtár alatt létrehozott külön mappát használja. Ha más helyre mentenél, az `$out` értékét változtasd meg.

```powershell
$ErrorActionPreference = 'Stop'
$app = Join-Path $env:LOCALAPPDATA 'YTDownloader'
$exe = Join-Path $app 'YTDownloader.exe'
if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Missing $exe" }
$out = Join-Path $env:USERPROFILE 'Videos\Agent Media'
New-Item -ItemType Directory -Force -Path $out | Out-Null
& $exe --version --json
& $exe capabilities --json
& $exe profiles list --json
```


A telepített program alapértelmezett helye `%LOCALAPPDATA%\YTDownloader\YTDownloader.exe`. Az ügynök indítóparancsához az itt kapott teljes EXE-út kell. Kapcsolók nélkül a grafikus ablak indul. A verziókérésnél az `1.5.12` értéket keresd. A másik két kérés helyben olvassa ki a képességeket és a profilokat.

Az első kapcsolódáshoz elég egy jóváhagyott mappa és az öt alapművelet. A gazdagépben külön ellenőrizd, milyen parancsokat indíthat az ügynök. Aki tetszőleges helyi programot futtathat, a CLI-t is közvetlenül eléri a Windows-felhasználó jogaival.

## 2. Első mentés PowerShellből

A mintacémet a futtatás előtt cseréld a saját vagy engedéllyel használható videó címére. A következő lépések már elérik a szolgáltatót. A `probe` megmutatja a forrás sávjait. A következő kérés csak a képet kéri. A program egy munkaazonosítót ad, amellyel az állapot a kliens újraindítása után is követhető.

```powershell
$url = 'https://youtu.be/YE7VzlLtp-4'
& $exe probe --url $url --guest --json
$key = [guid]::NewGuid().ToString('N')
$reply = & $exe download --url $url --guest --quality 2160p --video-only --output $out --wait-seconds 0 --idempotency-key $key --json | ConvertFrom-Json
$reply | Select-Object job_id,status,exit_code,access_mode
while ($reply.next) {
    $id = $reply.job_id
    $reply = & $exe jobs status $id --wait-seconds 5 --json | ConvertFrom-Json
}
$reply.items | Select-Object index,status,selected_quality,file_path
```


A sorba állítás után a folyamat kilépési kódja már 0 lehet, miközben a JSON `exit_code` mezője még `null`. Addig kövesd a `next` mezőt, amíg a munka lezárul. Ezután ellenőrizd a tételeket és az elkészült fájlokat. A rövid PowerShell-minta érvényes JSON-választ és az alapértelmezett vendégprofilt feltételezi.

2160p kérésnél az automatikus választás 2160p, 1440p, 1080p, 720p, 480p és 360p felbontást próbál. A `--fallback exact` egyetlen fokozatot enged. A `--fallback lower` kisebb felbontást is elfogad. A `--dry-run` megmutatja a tervet. A forrás felderítéséhez így is szükség lehet hálózatra. Köteghez ismételd meg a `--url` kapcsolót. Legfeljebb 100 cím adható át. Lejátszási listához külön `--scope playlist` és korlátozott `--playlist-limit` tartozik.

### Ha hiányzik a kért nyelv

```powershell
& $exe download --url $url --guest --audio-lang hu --strict-language --subtitles hu,en --strict-subtitles --output $out --json
& $exe download --url $url --guest --audio-only mp3 --output $out --json
& $exe download --url $url --guest --subs-only --subtitles hu --output $out --json
```


Az első kérés magyar hangot, továbbá magyar és angol feliratot kér. A szigorú kapcsoló miatt hiányzó nyelvnél a program leállhat. Kérd le a sávokat, mutasd meg a tényleges lehetőségeket, majd várj az új választásra. A nyelvi gyorsgomb egy választást tesz kényelmesebbé. A felvételhez új sávot a forrás szolgáltathat. Azonos nyelvű sávoknál a frissen kapott azonosító dönt. Profil- vagy jogosultságváltás után kérj új listát. A cseh nyelv kódja `cs`.

A második parancs MP3-at készít. A harmadik csak a magyar feliratot kéri. Az egyszeri felülírás egy teljes választócsoportot vált le. A `--no-subtitles` erre a kérésre kikapcsolja a korábbi feliratválasztást.

## 3. Python és más alkalmazások

Külön argumentumokkal indítsd a folyamatot. A `--json` egyetlen UTF-8 JSON-választ ad a szabványos kimeneten. A `--request -` után a szabványos bemenet egyetlen objektumot fogad. A művelet a parancsban marad. A kötőjel helyén UTF-8 fájlút is megadható. Ilyenkor minden műveleti mező az objektumba kerül. Kötegnél a `urls` egy lista. A modell vagy a videó címe ne válhasson végrehajtható parancsszöveggé.

Közvetlenül futtatva a példa csak a profilokat listázza. A `download(url, output, key)` függvényt saját programból hívd meg, jóváhagyott címmel, teljes helyi mappanévvel és a kéréshez elmentett egyedi ismétlésvédő kulccsal. A kulcs csak azonos kérés újraküldésére szolgál. Eltérő kérésre 17 érkezhet.

```python
import json
import os
from pathlib import Path
import subprocess
import time

exe = Path(os.environ["LOCALAPPDATA"]) / "YTDownloader" / "YTDownloader.exe"

def call(verb, arguments, timeout=90):
    p = subprocess.run(
        [str(exe), *verb, "--request", "-", "--json"],
        input=json.dumps(arguments, ensure_ascii=False).encode("utf-8"),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, shell=False,
    )
    if len(p.stdout.splitlines()) != 1:
        raise RuntimeError(f"No single JSON response (process {p.returncode})")
    result = json.loads(p.stdout.decode("utf-8"))
    if p.returncode != (result["exit_code"] or 0):
        raise RuntimeError("Unexpected process status")
    return result

def download(url, output, key):
    args = dict(url=url, output=str(output), guest=True, wait_seconds=0,
                quality="2160p", mode="video_only", idempotency_key=key)
    result = call(["download"], args)
    until = time.monotonic() + 300
    while result.get("next"):
        follow = result["next"]
        if follow["tool"] != "ytd_job_status":
            raise RuntimeError("Unexpected continuation")
        q = follow["arguments"]
        if q["job_id"] != result["job_id"]:
            raise RuntimeError("Job identity changed")
        if time.monotonic() >= until:
            return result
        result = call(["jobs", "status"], q)
        if result.get("next"):
            time.sleep(1)
    return result

if __name__ == "__main__":
    print(call(["profiles", "list"], {})["exit_code"])
```


Ha lejár a kliens saját időkerete és marad `next`, mentsd el ezt az objektumot a feladat folytatásához. Az ablak vagy kliens bezárása után a munka még futhat. Ha elveszett a válasz, először az eredeti azonosítót keresd, vagy küldd újra az azonos kulcsú, változatlan kérést. A kód csak a várt állapotlekérdezést indítja el. Más műveletet nem futtat egy visszakapott szöveg alapján.

## 4. MCP-beállítás három kliensben

A kliens ugyanazon a Windows-gépen elindítja a telepített alkalmazást, és két adatfolyamon tartja vele a kapcsolatot. A program a szabványos bemenetről olvas és a szabványos kimenetre válaszol. A kliensben a helyi **stdio** típust válaszd. Távoli bővítménygazda, konténer és WSL esetén külön ellenőrizd, hol indul a folyamat, és ott elérhető-e a telepített EXE.

### Mindkét helykitöltő feloldása

Indulj az első szakasz PowerShell-változóiból. A `__EXE__` és `__OUTPUT__` szövegeket a kliens változtatás nélkül adná át. Az alábbi részlet a meglévő példafájlból két kész JSON-mintát ír a terminálra. A saját beállításaidat te szerkeszted.

```powershell
$template = Join-Path $app 'examples\agent-stdio.json'
$entry = (Get-Content -LiteralPath $template -Raw -Encoding UTF8 | ConvertFrom-Json).mcpServers.yt_downloader
$entry.command = (Resolve-Path -LiteralPath $exe).Path
$entry.args[-1] = (Resolve-Path -LiteralPath $out).Path
@{ mcpServers = @{ yt_downloader = $entry } } | ConvertTo-Json -Depth 8
@{ servers = @{ yt_downloader = @{ type = 'stdio'; command = $entry.command; args = $entry.args } } } |
    ConvertTo-Json -Depth 8
```


A meglévő konfigurációban csak a kiválasztott bejegyzést illeszd a megfelelő objektumba. A JSON-ban `C:\\Users\\Example\\Videos\\Agent Media` jelöl egy egyszeres választójeleket tartalmazó útvonalat. A TOML egyszeres idézőjeles szövegében egyetlen fordított perjel kell. A szóközt tartalmazó út egyetlen argumentum marad. A `command` mezőbe az idézőjelek közötti útvonalon kívül kapcsoló nem kerülhet. A mentett beállításban közvetlen, teljes elérési utat használj.

### Codex CLI és szerkesztőbővítmény

A szokásos felhasználói fájl `%USERPROFILE%\.codex\config.toml`. Illeszd be a táblát, és írd be a két tényleges elérési utat. Újratöltés után a `codex mcp list` paranccsal és a `/mcp` nézetben ellenőrizheted a kiszolgálót. [MCP beállítása](https://developers.openai.com/codex/mcp/) · [A konfiguráció helye](https://developers.openai.com/codex/config-basic/)

```toml
[mcp_servers.yt_downloader]
command = '__EXE__'
args = ['mcp', '--stdio', '--toolset', 'basic', '--allow-output', '__OUTPUT__']
```


### Claude Desktop

A **Settings → Developer → Edit Config** nyitja meg a konfigurációt. Windows alatt ez általában `%APPDATA%\Claude\claude_desktop_config.json`. Az első JSON-minta bejegyzését a `mcpServers` objektumba illeszd. Teljesen lépj ki a kliensből, indítsd újra, majd nézd meg az elérhető csatlakozókat. [Claude Desktop helyi kiszolgálói](https://modelcontextprotocol.io/docs/develop/connect-local-servers)

```json
{
  "mcpServers": {
    "yt_downloader": {
      "command": "__EXE__",
      "args": ["mcp", "--stdio", "--toolset", "basic", "--allow-output", "__OUTPUT__"]
    }
  }
}
```


### Visual Studio Code

A helyi szerkesztőben az **MCP: Open User Configuration** parancs a felhasználói `mcp.json` fájlt nyitja meg. Megbízható munkaterületen a `.vscode/mcp.json` is használható. A második JSON-mintát a `servers` alá illeszd. Az **MCP: List Servers** parancsnál ellenőrizd az indulást, a helyi engedélykérést és a megjelent eszközöket. A külön hordozható Copilot-fájlok saját `mcpServers` felépítést használhatnak. [A VS Code által kezelt MCP-konfiguráció](https://code.visualstudio.com/docs/agents/reference/mcp-configuration)

```json
{
  "servers": {
    "yt_downloader": {
      "type": "stdio",
      "command": "__EXE__",
      "args": ["mcp", "--stdio", "--toolset", "basic", "--allow-output", "__OUTPUT__"]
    }
  }
}
```


Az ügyféldokumentációk alapján összeállított formátumokat és a helyi kiszolgáló működését külön ellenőrizheted. A vállalati házirend és a telepített kliens változata korlátozhatja a helyi indítást. Indítási jogosultság módosításakor zárd le a régi folyamatot, indítsd újra, és kérd le újra az eszközlistát.

## 5. Hozzáférés a gazdagép indításakor

A kliens indítási argumentumait a helyi tulajdonos választja ki. A modell a meghirdetett művelet paramétereit adhatja meg. A legkisebb jogosultságú kiszolgáló is menthet fájlt az engedélyezett mappába. Kapcsolódás után elsőként az eszközlistát ellenőrizd.

| Kapcsoló | Mit engedélyez? |
| --- | --- |
| `--toolset basic` | Öt művelet. Sávok, egyedi és kötegelt mentés, állapot és megszakítás. |
| `--toolset standard` | További négy művelet. Újrapróbálás, diagnosztika, eszközállapot és képességek. |
| `--toolset extended` | Munkalisták, előzmények, ellenőrzés, napló és az elmentett beállítások, profilok, nyelvek olvasása. |
| `--allow-output DIR` | Engedélyezett helyi célmappa. Ismételhető. Alapesetben az alkalmazás `downloads` mappája a gyökér. |
| `--allow-settings-write` | Csak extended mellett. Profil-, beállítás- és nyelvmódosítás. |
| `--allow-tool-updates` | Standard vagy extended mellett. Összetevők frissítése. |
| `--allow-desktop` | Extended mellett engedélyezi a kimeneti mappa megmutatását a helyi gépen. |
| `--allow-account-profile editor` | A szerver az adott saját profil jelenlegi példányához kötődik. A helyi jóváhagyással használható, basic módban is. Standard és extended mellett állapotlekérdezést is ad. |
| `--allow-account-management` | Extended és megnevezett profil esetén kapcsolási és megújítási kérelem, illetve függő kérelem visszavonása. |
| `--allow-account-disconnect` | Extended és megnevezett profil mellett a helyi tulajdonos külön leválasztási engedélyét is megköveteli. |

A két példa külön indítás. Mindegyik a bemeneti üzenetekre vár. A csatlakozó konfigurációjában ugyanezeket a kapcsolókat add meg külön argumentumokként.

```powershell
& $exe mcp --stdio --toolset basic --allow-output $out
& $exe mcp --stdio --toolset extended --allow-output $out --allow-account-profile editor --allow-account-management
```

A másodikhoz létező `editor` profil szükséges. Ha törlöd és ugyanazon a néven létrehozod, indítsd újra a kiszolgálót. Az új profilnak új tulajdonosi jóváhagyás kell. Az engedélyezett gyökéren kívülre mutató konkrét cél 13-as hibát ad. Ha a mentett cél kívül esik az engedélyezett területen, kihagyott cél esetén a program engedélyezett gyökeret választ. Külön helyi mappát adj meg. A megosztások, átirányított útvonalak, a védett tár és a futtatási állományok kívül esnek ezen a példán.

## 6. Saját MCP-kliens

A valódi folyamat indítási argumentumai `[EXE, "mcp", "--stdio", "--allow-output", OUTPUT]`. A szabványos bemenethez, kimenethez és hibakimenethez külön cső kell. Egy sor egy UTF-8 JSON-RPC üzenet, LF sorvéggel. Minden írás után ürítsd a puffert. A válaszokat egyedi azonosítóval párosítsd, mert érkezési sorrendjük eltérhet. A hibakimenetet önállóan olvasd.

**Állapottartó kapcsolat.** Az első válasz után ellenőrizd a verziót, küldd el az inicializálási értesítést, majd kérd az eszközöket. A mintában szereplő munkaazonosító kitalált. Tiszta környezetben az utolsó kérés 16-os alkalmazáshibát ad. Így a hibakezelést hálózat nélkül is ellenőrizheted.

```jsonl
{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"local-review","version":"1.0"}}}
{"jsonrpc":"2.0","method":"notifications/initialized"}
{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}
{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"ytd_job_status","arguments":{"job_id":"job_01JK2VZ9","wait_seconds":0}}}
```


**Állapotmentes felderítés.** Ehhez külön folyamatot használj. A két metaadatmezőt az összes további kérésben, a `tools/call` műveletben is tartsd meg. Ellenőrizd a felfedezéskor visszaadott verziókat.

```jsonl
{"jsonrpc":"2.0","id":1,"method":"server/discover","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}}}
{"jsonrpc":"2.0","id":2,"method":"tools/list","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}}}
```


A protokollszintű `error` mezőt először ellenőrizd. Az alkalmazás eredménye a `result.structuredContent` objektum. Nézd meg az `isError`, majd a `status` és az `exit_code` értékét is. Üzenet megszakítására a `notifications/cancelled` értesítésben a kérés `requestId` azonosítóját add meg. Egy mentett munka leállításához a `ytd_cancel` eszköznek a `job_id` kell. A kliens bezárásakor zárd le a bemeneti csövet, majd várd meg a folyamat végét.

A `next` mező a munka következő lekérdezését adja. A `next_cursor` a következő oldalt jelöli. A letöltési tételeknél az utóbbi a `page.next_cursor` alatt található. A lapozáshoz őrizd meg az eredeti szűrőket, profilt és a kliensfolyamatot. A `cursor` csak az eredeti környezetben használható. Lejárat vagy ütközés után kérd le újra az első oldalt.

### Példák a tools/call params mezőjére

```jsonl
{"name":"ytd_probe","arguments":{"url":"https://youtu.be/YE7VzlLtp-4","guest":true,"limit":10}}
{"name":"ytd_download","arguments":{"url":"https://youtu.be/YE7VzlLtp-4","mode":"video_only","quality":"2160p","guest":true,"wait_seconds":0,"idempotency_key":"cut-151-001"}}
{"name":"ytd_job_status","arguments":{"job_id":"job_01JK2VZ9","wait_seconds":5}}
```

Minden sor külön objektum. A mintacím helyére az engedélyezett videó kerül. A folytatáshoz az előző válasz `next.arguments` mezőjét add át a megjelölt eszköznek. Egy ügynöknek ezt az utasítást adhatod:

> Kérd el tőlem az engedélyezett videó címét és a célmappát. Használj vendégmódot, hacsak külön nem engedélyezem a kapcsolt fiók használatát. Először nézd meg a sávokat. Ha a kért nyelv hiányzik, sorold fel a lehetőségeket, és kérdezz rá a cserére. Kövesd a már elindított munkát. Sorold fel a ténylegesen ellenőrzött fájlokat és az esetleges hiányokat. Mentett beállítás, kapcsolat vagy eszközfrissítés előtt kérj külön jóváhagyást.

## 7. Saját profil és helyi fiókengedély

Olvasd ki az aktuális `data.revision` mezőt minden profilírás előtt. Az alábbi példa létrehozza az `editor` profilt, majd felveszi a japán nyelvet. Ha az azonosító foglalt, állj meg, és olvasd be az aktuális állapotot. Másoláskor a médiaopciók, nyelvek és megjegyzett feliratok kerülnek át. A másolat új azonosítóval, vendégként indul.

```powershell
$rev = (& $exe profiles list --json | ConvertFrom-Json).data.revision
& $exe profiles create editor --display-name 'Editor' --revision $rev --json
$rev = (& $exe profiles show editor --json | ConvertFrom-Json).data.revision
& $exe languages add ja --profile editor --revision $rev --json
& $exe languages list --profile editor --json
```


A `profiles save` az összes médiafelülírást egyszerre cseréli. Egyetlen mező szerkesztése előtt olvasd be a többit. A 17-es ütközésnél hasonlítsd össze a két állapotot. A `default` azonosító védett. Egy saját profil a globális értékekből indul ki. Az egyszeri kérés felülírhatja a mentett választást.

| Cél | CLI | MCP |
| --- | --- | --- |
| Vendég alapbeállításokkal | A profil kihagyása | A profil kihagyása |
| Média és engedélyezett kapcsolat | `--profile editor` | `{"profile":"editor"}` |
| Egyszeri vendégkérés | `--profile editor --guest` | `{"profile":"editor","guest":true}` |
| Kapcsolat nélkül álljon le | `--profile editor --require-account` | `{"profile":"editor","require_account":true}` |
| Csak egy jóváhagyott verzióval induljon | Az előzőhöz `--account-revision c17` | Az előzőhöz `"account_revision":"c17"` |

A `c17` helyére a tényleges fiókverzió kerül. A helyi állapot a csatorna engedélyét mutatja. Egy adott privát videó megosztása külön feltétel. Normál kérésnél a saját profil használható kapcsolat hiányában vendégként indulhat. Ellenőrizd az `access_mode` mezőt. Már elindult kapcsolt munka nem válthat másik fiókra vagy vendégre.

A kapcsolás a tulajdonos külön kérése. Először nézd meg a helyi állapotot. Az alábbi példa egy kapcsolat nélküli egyéni profilra vonatkozik. A `connect` a kérelmet rögzíti. Megújításhoz az `account renew` művelet tartozik. A kapcsolati verzió és a beállításfájl revíziója egymástól független.

```powershell
$status = (& $exe account status --profile editor --json | ConvertFrom-Json).data
$attempt = [guid]::NewGuid().ToString('N')
$request = (& $exe account connect --profile editor --account-revision $status.account_revision --idempotency-key $attempt --json | ConvertFrom-Json).data
& $exe account status --profile editor --request-id $request.request_id --json
```


**A csatorna kapcsolása.** Nyilvános videókhoz nem kell bejelentkezés vagy API-beállítás. A beépített `default` profil mindig vendégként működik. Válassz saját profilt, majd nyisd meg a **Settings → YouTube** lapot.

1. Kattints a **Continue with Google** gombra. A bejelentkezés mindig a Chrome-ban indul. A telepítő tartalmazza az alkalmazás regisztrációját. A csatorna kapcsolásához nincs szükség fejlesztői fiókra, JSON-ra vagy munkamenetfájlra. A **Google sign-in is limited to invited accounts.** üzenet esetén meghívott Google-fiókot válassz.
2. Válaszd ki a fiókodat a Chrome-ban, majd hagyd jóvá a Google oldalán az olvasási jogosultságot (`youtube.readonly`) a későbbi ellenőrzésekhez. A Chrome a saját gépeden nyitott ideiglenes címre (`127.0.0.1`) tér vissza. Várd meg a **Verified channel** jelzést a beállítások között. A **Cancel** gombbal megszakíthatod a bejelentkezést. Ha a YouTube pontosan egy csatornát igazol vissza, a program a profil Windows DPAPI-val védett tárolójába menti a csatorna azonosítóját, nevét és az OAuth-klienshez kötött frissítési tokent. A hozzáférési tokent csak a memóriában kezeli.
3. A **Check channel** gombbal bármikor ellenőrizheted a YouTube-on ugyanazt a csatornát, a program újraindítása után is. Ha az engedély lejárt, vagy egy régebbi verzió csak a csatorna adatait mentette, a **Reconnect** gombbal kapcsolódhatsz újra. Ehhez beállított Google-kliens szükséges.
4. Az **Unlink channel** törli a csatorna helyi adatait és a frissítési tokent. A Chrome-ban bejelentkezve maradsz, és a Google oldalán megmarad az alkalmazásnak adott engedély.

A csatorna kapcsolása önmagában nem ad letöltési hozzáférést, sem CLI- vagy MCP-engedélyt.

**Letöltési hozzáférés.** A csatorna kapcsolásával ellenőrizheted, melyik csatornát választottad. A hagyományos letöltőmotor fiókkal végzett letöltéseihez külön jóváhagyott munkamenet kell. Az **Advanced** alatt kattints a **Set up download access → Choose session file (.txt)** gombra. Válaszd ki a saját, már meglévő, engedéllyel használható helyi Netscape formátumú munkamenetfájlodat, amely csak YouTube-adatokat tartalmaz. Védd az eredeti fájlt. A munkamenet a megjelenített csatornáétól eltérő fiókhoz is tartozhat. Jóváhagyás előtt ellenőrizd az engedélyeket. A **Disconnect** gombbal visszavonhatod a mentett munkamenetet és az engedélyeit.

**A videó megnyitása.** Az **Advanced → Open video links in** beállítás a **Watch on YouTube** gombra vonatkozik. Az alapértelmezett **Automatic** beállítás a legutóbb aktív támogatott Chrome- vagy Edge-ablakot használja, ha elérhető. Egyébként a **Default browser** szerint a Windows alapértelmezett böngészője nyílik meg. Kézzel is választhatsz a **Default browser**, **Chrome** és **Edge** közül.

Több Chrome-profil esetén az **Automatic** csak akkor céloz meg egy normál profilt, ha a Windows adataiból egyértelműen azonosítható. Ha a profil bizonytalan, válassz böngészőt, és ellenőrizd a fiókot a YouTube oldalán. A program a Windows által közölt ablak- és profiladatokat használja. Nem figyeli az ablakcímeket, nem olvassa a böngészési előzményeket vagy a böngésző profilfájljait. A bejelentkezés a böngészőben marad.

A főablakban a **Watch on YouTube** gomb egyetlen érvényes, támogatott YouTube-videónál jelenik meg. A mentett böngészőbeállítást követi, amely kezdetben **Automatic**. Az oldal megnyitása nem ad letöltési engedélyt.

**Jóváhagyás előtt** ellenőrizd a profilt, a kérelem forrását és azonosítóját. A CLI és az MCP számára külön engedélyezheted a használatot és a leválasztást. A függő kérelem a létrehozásától számított tíz percig érvényes. A **Test connection** ellenőrzi a mentett munkamenetet. A **Reject** gombbal elutasíthatod a függő kérelmet. Jelszót, kódot, munkamenetadatot és útvonalat ne adj meg beszélgetésben, parancsban vagy naplóban.

A `default` profil mindig vendégként működik. Windows 11-en a 22000-es buildtől a **Settings → Profiles → Enable Windows Hello** gombbal bekapcsolhatod a saját profil megnyitásának védelmét az asztali alkalmazásban. A CLI és az MCP engedélyei ettől függetlenek.

Korhatáros videó mentéséhez nagykorúnak kell lenned és rendelkezned kell a szükséges engedélyekkel. Ha a YouTube igazolást kér, kattints a **Verify age on Google** gombra. A [Google oldalán](https://myaccount.google.com/age-verification) ugyanazt a fiókot válaszd. A CLI és az MCP az `AUTH_REQUIRED` hibánál az `error.action` mezőben adja meg a linket. Az asszisztens várja meg, amíg te befejezed az ellenőrzést. Ezután próbáld újra a letöltést, szükség esetén a **Renew** gombbal frissítsd a kapcsolatot.

Az interaktív terminálban az `account approve --profile editor --request-id ID` nyitja meg a helyi ablakot. Kliensbeállításokba se írj titkokat.

A tízperces határidő alatt ugyanabból a kliensből kérdezd le az állapotot 2, majd 5, később 10 másodperces időközönként. Egyszerűbb esetben várd meg a tulajdonos jelzését. Lezárt kérelemnél hagyd abba a lekérdezést. A `can_use` és a friss fiókverzió alapján dönts a folytatásról. Az engedély változásakor a régi hatókörhöz kötött munkák és eredmények elérhetetlenné válhatnak. A már lementett fájl megmarad.

### Kapcsolatpróba videó nélkül

Az eszközlistában alaphelyzetben öt bejegyzésnek kell megjelennie. Egy üres próbatelepen hívd meg a `ytd_job_status` eszközt a `{"job_id":"job_01JK2VZ9","wait_seconds":0}` argumentumokkal. A kitalált azonosítóhoz 16-os alkalmazáshiba tartozik. Ha ezt látod, a kliens elérte a helyi szolgáltatást, és megkapta a válaszát. Valódi munkához a visszakapott azonosító kell.

1. Ha nincs eszköz, futtasd az `& $exe --version --json` parancsot ugyanazzal a Windows-felhasználóval. Ellenőrizd a kliensben a feloldott elérési utat, a két helykitöltő cseréjét és az idézőjeleket.
2. Ha a folyamat rögtön leáll, nézd meg a kliens helyi hibanaplóját. Az `& $exe mcp --help` megmutatja a telepített verzió indítási kapcsolóit. Az `mcp` és a `--stdio` külön argumentum.
3. Ellenőrizd, hogy a célmappát az adott felhasználó eléri és írhatja. Az útvonal szóközt is tartalmazhat. Hibás indítási jogosultság esetén az eszközlista még üres lehet.
4. Ha néhány művelet hiányzik, ellenőrizd az engedélyezett készletet. A legkisebb szükséges bővítést válaszd, majd indíts új kapcsolatot.
5. Ha egy munka 16-os hibát ad, ellenőrizd a profilpéldányt és az eredeti hozzáférést. A korábbi lapozóazonosító új kliensben érvényét vesztheti. Ilyenkor kezdj új első oldallal.

### Eredmény folytatása és ellenőrzése

A második szakaszban kapott `$id` alapján kérheted a vendégmunka állapotát, eseményeit és a 0. tétel kimeneteinek ellenőrzését. Egy tételhez több elkészült fájl tartozhat. Mindig ténylegesen elkészült tételt válassz, és a kapott indexet írd be.

```powershell
$id = $reply.job_id
& $exe jobs status $id --wait-seconds 0 --json
& $exe jobs log $id --limit 10 --json
& $exe verify --job $id --index 0 --json
```


A 0. tétel újbóli futtatásához külön jóváhagyás után indítható a `jobs retry ID --indices 0 --wait-seconds 0 --json` művelet új ismétlésvédő kulccsal. Mentsd el az új munkaazonosítót. Az újrafelhasználás előtt a fájl tartalmát és sávjait is ellenőrizni kell. Az előzményben szereplő név önmagában kevés.

### A kliens eltávolítása

Állítsd le az adott kiszolgálót, töröld a név szerinti bejegyzését a kliens saját konfigurációjából, és indítsd újra a klienst. A fiókhasználati engedélyt külön, a helyi profilnál vonhatod vissza. A már elindított munkák közben tovább futhatnak. Leválasztás előtt nézd át az állapotukat. Az elkészült média a lemezen marad.


<a id="operations"></a>
## 8. Mind a 30 művelet

A CLI-oszlop az indító parancsszót adja. Gépi feldolgozáshoz add hozzá a `--json` kapcsolót. Az MCP-hívásnál a meghirdetett bemeneti sémát kövesd. Az interaktív jóváhagyás kizárólag a helyi kezelőé.

| CLI | MCP | Jog | Feladat |
| --- | --- | --- | --- |
| `download` | `ytd_download` | `basic` | Egy videó mentése |
| `download --url A --url B` | `ytd_download_batch` | `basic` | Több cím közös beállításokkal |
| `probe` | `ytd_probe` | `basic` | Sávok lekérdezése |
| `jobs status` | `ytd_job_status` | `basic` | Állapot, várakozás, eredmények |
| `jobs cancel` | `ytd_cancel` | `basic` | Megszakítás kérése |
| `jobs retry` | `ytd_retry` | `standard` | Kijelölt vagy hibás tételek újraindítása |
| `doctor` | `ytd_doctor` | `standard` | Helyi ellenőrzés |
| `tools check` | `ytd_tools_status` | `standard` | Eszközverziók ellenőrzése |
| `tools update` | `ytd_update_tools` | `maintenance` | Engedélyezett összetevő frissítése |
| `capabilities` | `ytd_capabilities` | `standard` | Telepített képességek lekérése |
| `jobs list` | `ytd_jobs` | `extended` | Munkák listája |
| `history list` | `ytd_history` | `extended` | Mentések előzményei |
| `verify` | `ytd_verify` | `extended` | Kimenet újbóli ellenőrzése |
| `settings show` | `ytd_settings` | `extended` | Globális értékek lekérése |
| `settings set` | `ytd_save_settings` | `settings-write` | Globális értékek módosítása |
| `profiles list` | `ytd_profiles` | `extended` | Profilok és verziójel |
| `profiles save` | `ytd_save_profile` | `settings-write` | Profil felülírásainak cseréje |
| `jobs log` | `ytd_job_log` | `extended` | Munkaesemények |
| `reveal` | `ytd_reveal` | `desktop` | Mappa megnyitása |
| `profiles create` | `ytd_create_profile` | `settings-write` | Új profil vagy másolat |
| `profiles show` | `ytd_profile` | `extended` | Egyetlen profil adatai |
| `profiles delete` | `ytd_delete_profile` | `settings-write` | Saját profil törlése |
| `languages list` | `ytd_languages` | `extended` | Nyelvgombok listája |
| `languages add` | `ytd_add_language` | `settings-write` | Nyelvgomb hozzáadása |
| `languages remove` | `ytd_remove_language` | `settings-write` | Nyelvgomb eltávolítása |
| `account status` | `ytd_account_status` | `account` | Helyi állapot és használati jog |
| `account connect` | `ytd_account_connect` | `account-management` | Kapcsolási kérelem |
| `account renew` | `ytd_account_renew` | `account-management` | Megújítási kérelem |
| `account cancel` | `ytd_account_cancel` | `account-management` | Kérelem visszavonása |
| `account disconnect` | `ytd_account_disconnect` | `account-disconnect` | Kapcsolat leválasztása |

<a id="errors"></a>
## 9. Hibák és karbantartás

A lekérdezések adatai a `data` alatt találhatók. A letöltés és az eszközfrissítés saját áttekintő választ ad. Az elfogadott munka befejezéséig kövesd a `next` mezőt. Ellenőrizd az egyes fájlokat és a hiányzó elemeket, mielőtt másik programnak továbbadod az eredményt.

| Kód | Következő lépés |
| --- | --- |
| 0 | Ellenőrizd az állapotot. Lehet sorban álló munka, új fájl, újrafelhasznált fájl vagy előnézet. |
| 1, 2 | Belső hibánál szűrt diagnosztikát őrizz meg. Hibás kérésnél ellenőrizd a kapcsolókat és a sémát. |
| 3, 4 | Nézd át a részben sikeres tételeket. Találat hiányában ellenőrizd a szűrőket. |
| 5, 6, 7 | A tulajdonossal ellenőrizd a belépést és a hozzáférést. Hiányzó formátumnál vagy sávnál mutasd meg az engedélyezett alternatívákat. |
| 8, 9 | Vizsgáld meg a szükséges összetevőket és a hálózati hibát. |
| 10, 11, 12 | Ellenőrizd az írási jogot, a kimeneti fájl épségét és a párhuzamos frissítéseket. |
| 13, 14, 15 | Nézd át a helyi engedélyeket, a frissítési eredményt és a profil érvényességét. |
| 16, 17 | Ellenőrizd a munka hatókörét. Ütközéskor olvasd újra az állapotot vagy indítsd újra a lapozást. |
| 18, 19, 130 | Időtúllépésnél kérj állapotot, többféle hibánál vizsgáld a tételeket, megszakításnál várd meg a lezárást. |

```powershell
& $exe doctor --json
& $exe tools check --json
& $exe mcp --help
```


Az összetevők ellenőrzése elérheti a kiadók oldalait. Jóváhagyott frissítéshez zárd le a futó munkákat, majd futtasd a `tools update --component all --json` parancsot. A kapott munka állapotát kövesd a végéig. Nézd át az összetevők eredményeit és ismételd meg a diagnosztikát. A kliens indítási engedélyeinek változása után indíts új MCP-folyamatot.
