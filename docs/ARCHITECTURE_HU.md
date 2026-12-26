# YouTube Downloader 1.5.12 architektúra

## Az 1.5.12 közös műveletei

A parancssori és az MCP-felület az alkalmazási szolgáltatásnak adja át a szerződés szerint ellenőrzött kérést. A Tk-ablak ugyanezt a profiltárat és fiókszolgáltatást használja. A helyi jóváhagyás a grafikus felülethez tartozik.

| Réteg | Modulok | Felelősség |
| --- | --- | --- |
| Bemenet | `cli.py`, `mcp_server.py`, `contracts.py` | Művelet, típus, URL, megengedett mezők, kimeneti szerződés. Az MCP látható műveleteit a megbízható indítási környezet szűri. |
| Beállítások | `application.py`, `profile_store.py` | Gyári, globális, profil- és kérésértékek sorrendje. A választócsoportok együtt cserélődnek. A fájl revíziója a tartalmat is azonosítja. A mentés közös zárral, helyi ideiglenes fájllal és atomi cserével történik. |
| Hozzáférés | `account_policy.py`, `account_service.py`, `session_vault.py` | A névhez az aktuális profilpéldány tartozik. A gépi kliens engedélyét a kiszolgáló és a helyi tulajdonos együtt határozza meg. A vendégút kihagyja a védett munkamenetet. |
| Végrehajtás | `jobs.py`, `job_store.py` | Sorba állítás, állapot, azonos kérés újraküldése, megszakítás és helyreállítás. A hatókör része a hozzáférési mód és a rögzített kapcsolati verzió. |
| Média | `media_probe.py`, `media_select.py`, `media_export.py`, `media_pipeline.py` | Forrásleírás, sávválasztás, átmeneti eredmények, ellenőrzés és közzététel. A külső eszköznek csak a végrehajtáshoz szükséges helyi bemenet adható át. |
| Felület | `profile_ui.py`, `account_ui.py`, `media_ui.py`, `automation_ui.py` | Külön szerkesztési állapot, jóváhagyás, előnézet és műveletkövetés. A személyes adatokat a felület profilváltáskor üríti. |
| Karbantartás | `maintenance.py`, `tool_access.py`, `app_paths.py` | Ellenőrzött eszközút, ideiglenes generáció, használati zár és aktiválás. |

A tartós médiaopciók egyetlen forrása a `profiles.json`. A korábbi fájl migráció előtt olvasható, a `migration_report()` visszaadja a forrás lenyomatát, az ismeretlen mezők számát és a kézi megfeleltetést igénylő sablonmezőket. A virtuális első állapot a fájl létrehozása előtt is szerkeszthető. A visszaállításról az ember dönt. A megjegyzett feliratok külön adatok.

A telepítőbe épített Google Desktop klienssel a felhasználó a Chrome-ban választhat fiókot. A program a saját gépen, a 127.0.0.1 címen várja a választ, és ellenőrzi a kéréshez tartozó state értéket. A kódváltást PKCE védi. A csatorna azonosítóját, nevét és a klienshez kötött frissítési tokent a Windows DPAPI-val védett helyi profiltár őrzi. A hozzáférési token csak memóriában él. A letöltési munkamenetet a tulajdonos külön hagyja jóvá. A gépi kliensek a meglévő engedélyezési szerződést használják.

A jóváhagyás beolvasáskor ellenőrzi a helyi fájl méretét és a YouTube-hatókört. A rendszer a védett rekordot a Windows-felhasználóhoz, az adatkönyvtárhoz, a stabil alkalmazáskönyvtárhoz és a telepítő által kezelt azonosítóhoz köti. A PyInstaller folyamatonkénti kibontási mappája nem része a kötésnek. A jogosultsági verzió külön változik a beállításfájl revíziójától. A kapcsolt feladat a munkamenet beolvasása és a végső közzététel előtt ismét ellenőrzi a hozzáférést. A leválasztás ugyanazzal a zárral kerül sorra, mint a végleges közzététel.

### Saját privát videó mentése az eredeti fájlból

A Windows-alkalmazás önállóan működik. A használatához nincs szükség Codexre, AI-asszisztensre vagy AI-előfizetésre.

1. Válaszd a feltöltő csatornához kapcsolt személyes profilt, és illeszd be egy saját privát videód linkjét. A **Check download** csak a csatorna engedélyét használja. Megmutatja az eredeti felbontást, ha az adat elérhető. Ekkor még nem indul export.
2. Válassz **Video + audio** vagy **Video only** módot, MP4 vagy MKV formátumot, felbontási korlátot és célmappát. Kattints a **Download video** gombra. Ha megjelenik az **Enable private originals** kérés, a Chrome-ban ugyanazzal a Google-fiókkal hagyd jóvá a külön Google Data Portability engedélyt, amellyel a csatornát kapcsoltad. A letöltés jóváhagyás után automatikusan folytatódik.
3. Az engedélyt előre is megadhatod a **Settings → YouTube** lapon. Jóváhagyás előtt nézd meg, milyen időtartamot kínál a Google. Lejárat után itt újíthatod meg a kapcsolatot. Ha a Google meghíváshoz köti a belépést, meghívott fiókot válassz. A CLI és az MCP használatát külön-külön engedélyezd a beállításokban.

A Google a szerverén **az összes privát feltöltésedből** készíthet archívumot. Ez időbe telhet. Az alkalmazás beolvassa a fájljegyzéket, és csak a linkhez tartozó videófájlt tölti le. Ha a fájlt nem lehet egyértelműen azonosítani vagy külön lekérni, az átvitel leáll. A mentés eredményét a feladat állapotánál ellenőrizd.

A program a megadott felső határon belül elérhető legnagyobb felbontást menti. Csak a korlát felett csökkenti a felbontást, kisebb képet sosem nagyít fel. Ha a forrásnál nagyobb pontos felbontást kérsz, a program hibát jelez. A **Video + audio** megőrzi az eredeti hangot, ha van. Az igazoltan néma videót figyelmeztetéssel, hang nélkül menti. Ha kötelezően kértél egy hiányzó hangsávot, a mentés leáll. Hiányzó opcionális feliratnál a videó részleges eredményként menthető.

Kapcsolt csatornánál a **Download my upload** gomb rejtve marad. A kézi Studio-mentést olyan személyes Windows-profilban érheted el, amelyhez nincs csatorna kapcsolva.

A **Download my upload** gombbal kézzel indíthatod a saját feltöltésed mentését a YouTube Studióból. A **Download video** nem indít automatikus Studio-letöltést. A CLI és az MCP nem vezérli a Studiót.

A gépi felület eredményeit a v1 szerződés határozza meg. A GUI és az archívum történeti útvonalát az alábbi korábbi leírás és a csomagolt MP3-próba dokumentálja. A kiadáshoz szükséges külön próbahelyzetekről a [kiadási jegyzet](releases/v1.5.12_HU.md) ad áttekintést.

## Korábbi réteghatárok és változástörténet

Az 1.5.0 műveleti sorrendje, az audit bizonyítékai és a nyitott kockázatok a [kiadás architektúra-auditjában](REFACTOR_AUDIT_1.5.0_HU.md) szerepelnek.

## Cél és döntések

Kis Windows asztali alkalmazás marad, Tkinter/ttk felülettel, yt-dlp motorral és a csomag mellé tett Deno/FFmpeg eszközökkel. A videó-, hangsáv-, felirat-, dátumszűrési és archívumfunkciók megmaradnak. Nincs új frontend keretrendszer, DI-konténer vagy külön szerver: ezek a projekt méretéhez nem adnának arányos előnyt.

A korábbi modulbontás ellenére a `ui.py` vezényelte a letöltőmotort, összeállította az eredményt és háttérszálból hívta a Tk-t. Az 1.3.0 ezt a tényleges függőséget szünteti meg.

## Rétegek

| Modul | Felelősség | Határ |
| --- | --- | --- |
| `vod_downloader.py`, `main.py` | Kompatibilis indítás, indulási hiba megjelenítése | Nem tartalmaz letöltési üzleti logikát |
| `ui.py` | Felhasználói események, konfiguráció leképezése, műveletindítás, főszálon UI-frissítés | Minden Tk-hívás a főszálon történik |
| `ui_view.py` | Widgetfa, elrendezés, megjelenítési állapot | Nem importál motort/updatert, nem végez fájlműveletet |
| `ui_theme.py` | Színtokenek, ttk-stílusok, Windows címsor | Nem tárol alkalmazásállapotot |
| `branding.py`, `assets/` | Egységes név, Windows-azonosító és logók | Csomagolt erőforrás; nem a felhasználói adatmappa |
| `ui_events.py` | Szálbiztos postaláda, tiszta progress-formázás | A legutóbbi progressmintát tartja; végállapotot nem dob el |
| `download_service.py` | Egy teljes letöltési futás, megszakítás, tényleges eredmény | Nincs Tk-függőség; injektálható motorfactory |
| `downloader.py` | Letöltési terv, útvonalak, felirat-véglegesítés | Az opcióterv összeállítása nem indít letöltést |
| `formats.py`, `presets.py` | Formátumpreferenciák és fallback sorrend | Kért nyelv, kodekpreferencia, majd alapértelmezett hangsáv |
| `config.py` | Adatmodell, visszafelé kompatibilis migráció, normalizálás, atomi JSON-mentés | A hibás JSON nem íródik felül csendben |
| `updater.py`, `update_sources.py` | Letöltés, ellenőrzés, staging, visszaállítás, komponensenkénti eredmény | Nem jelent teljes sikert részleges hibára |
| `app_paths.py`, `platforms.py` | Script/EXE könyvtár, runtime import, mappanyitás | Az output relatív útja az alkalmazáshoz viszonyított |
| `logging_adapter.py`, `diagnostics.py` | Soros naplózás, warning/error számlálás, hibanapló | Konzol nélküli EXE-ben is látható hiba |
| `tool_access.py` | Folyamatközi olvasó- és írózár az eszközökön | Az operációs rendszer folyamatkilépéskor elengedi |
| `scripts/release_tools.py`, `release_archive.py`, `windows_smoke.py` | Verziózott build, manifest, hash és csomagellenőrzés | Csak tiszta, kanonikus belső repóból csomagol |

Az `AppView` szándékosan kis prezentációs alaposztály. Az `App` biztosítja a widgetek callbackjeit. Egy másik felület később közvetlenül a `DownloadService`-t használhatja; nem kell a Tk-osztályból letöltési logikát kimásolnia.

## Futási útvonal

```mermaid
flowchart LR
    UI[App / Tk főszál] --> Config[AppConfig]
    UI --> Worker[Letöltő háttérszál]
    Worker --> Service[DownloadService]
    Service --> Plan[DownloadPlan + format selector]
    Service --> Engine[yt-dlp / Deno / FFmpeg]
    Engine --> Files[Média + felirat + archívum]
    Service --> Mailbox[WorkerEvents + log queue]
    Mailbox --> Poll[Főszál: 100 ms polling]
    Poll --> UI
```

A worker nem hívja a `self.after`-t sem. A főszál legfeljebb 100 naplósort dolgoz fel ciklusonként, a megjelenített napló legfeljebb 2000 sor. A progressminták összevonódnak, így nagy sebességű letöltés sem hoz létre widgetfrissítésekből álló korlátlan sort.

## Eredmény és megszakítás

A `DownloadResult` struktúra külön tartalmaz állapotot, címkét, részletet, engine visszatérési értéket, warning/error számlálót és kész médiák számát. A siker számlálása a yt-dlp `MoveFiles` utófeldolgozási pontjához kötött; nem URL-eket, streamdarabokat vagy progress `finished` eseményeket számol.

- `success`: a motor nem jelzett hibát; archívum/dátumszűrő miatt akár nulla új média is lehet.
- `warning`: részleges elkészülés hibával, vagy warningokkal befejezett futás.
- `error`: sikertelen futás elkészült média nélkül.
- `cancelled`: a megszakítási jel feldolgozódott; a már elkészült média megmarad.
- Dry-run: külön szöveges eredmény, nincs letöltési könyvtár- vagy archívumírás.

A megszakítás kooperatív. A `threading.Event` a következő letöltési, szűrési vagy utófeldolgozási callbacknél érvényesül. Folyamatban lévő hálózati várakozást vagy FFmpeg-konverziót nem öl meg erőből. Bezáráskor az app megvárja a worker végét; eszközfrissítés közben nem enged lezárni. Ha később azonnali subprocess-megszakítás szükséges, az külön folyamatvezérlési feladat.

## Konfiguráció és fájlok

A meglévő config kulcsok és preset-címkék migrációja megmarad. A normalizáló tiszta függvény, nem módosítja a bemeneti szótárt. A hibás adattípusok alapértékre esnek vissza; a hibás dátumszöveg látható marad, és induláskor validációs hibát kap. A hibás JSON és a nem objektum gyökér explicit hibát okoz, az eredeti fájl megőrzésével.

A mentés azonos könyvtári ideiglenes fájlba, flush/fsync után atomi cserével történik. Kikapcsolt feliratopció sem törli a korábban kijelölt nyelveket. Bekapcsolt feliratnál legalább egy nyelvet ki kell választani.

A feliratnév a motor valós végleges fájlútvonalából készül: például `abc-def-EN.vtt`. Az utófeldolgozó a yt-dlp metadata-hivatkozását is módosítja, így a későbbi fájlmozgatás nem hivatkozik elavult névre.

## Eszközfrissítés

A yt-dlp wheel PyPI SHA-256 alapján ellenőrzött. A ZIP-ek elérésiút-kitörést, meghajtónevet és symlinket tartalmazó tagjai elutasításra kerülnek. Deno és FFmpeg staging után kerül cserére; az FFmpeg-eszközcsalád részleges hibája visszaállítást indít. Sikertelen visszaállításnál a korábbi fájlok mentése nem törlődik.

Az updater komponensenként jelent eredményt. A letöltési időkorlát és a hiányos HTTP-tartalom ellenőrzése létezik. A Deno/FFmpeg frissítési szolgáltató hitelessége továbbra is HTTPS-re támaszkodik; nincs külön publisher signature ellenőrzés. A release-manifest hash-e integritásellenőrzés, nem aláírás.

## Továbbfejlesztés

- Új preset: `presets.py` és `formats.py`, a fallback viselkedés regressziós tesztjével.
- Új letöltési szabály: előbb tiszta tervépítés; végrehajtási szabály a `DownloadService`-ben.
- Új UI-vezérlő: widget az `AppView`-ban, callback az `App`-ban; workerből csak esemény küldhető.
- Új konfigurációs mező: `AppConfig`, migráció, UI-leképezés, release-default egyezőség.
- Új eszközfrissítő: komponenseredmény, staging/visszaállítás, hibás letöltés és zárolt fájl tesztje.

## Teszt és kiadás

`./scripts/run_tests.ps1` szintaxisellenőrzést és unittest discovery-t végez, natív hibakódra azonnal hibával leáll. A tesztek ideiglenes konfigurációt és outputot használnak. A Tk-smoke tesztek valódi ablakgeometriát is ellenőriznek. A `test_engine_integration.py` valódi yt-dlp-vel dolgozik, generált WAV/VTT tartalommal és hálózat nélkül.

`./scripts/build_release.ps1` elkülönített Python 3.12 környezetben, rögzített függőségekkel tesztel és csomagol. Kimenet: `_release/v1.4.1/YouTube-Downloader-v1.4.1-win64.zip`. A manifest a forráscommitot, dependency/tool verziókat és fájlhasheket rögzíti. A build megismételhető ismert bemenetekkel; byte-azonos EXE-t nem ígér.

A root/outer Git-topológia történeti rendellenessége megmaradt. A build ellenőrzi, hogy közvetlenül a belső alkalmazásrepo a Git-gyökér, és az tiszta. Ez egyértelmű kiadási forrást ad a külső repository-k átrendezése nélkül.

## 1.3.1: interaktív vezérlőállapotok

A rádiógombok és jelölőnégyzetek saját sötét állapottérképet kapnak. A hover, lenyomott, kijelölt, billentyűzetfókuszos és letiltott állapot nem örökli a Clam világos hátterét. A ténylegesen feloldott Tk-stílusokon végzett regressziós teszt ellenőrzi a feliratok legalább 4.5:1 és a jelölések legalább 3:1 kontrasztját. [A vezérlőállapotok képe](ui/v1.3.1-control-states.png).

## 1.3.2: új helyi kiadás

Az 1.3.2 az 1.3.1 alkalmazás újraépítése új EXE-verzióval és csomagazonosítóval. A runtime viselkedése, a korábbi hover-javítás, a rögzített Python-függőségek és a csomagolt eszközverziók változatlanok. A kiadás helyi ZIP-et és Git-verziócímkét ad; GitHub-publikálás nem része.

## 1.4.0: arculat és eszközfrissítés

A `branding.py` az alkalmazás megjelenített nevének és Windows AppUserModelID-jének közös forrása. Az azonosító a Tk létrehozása előtt beáll; a telepítő ugyanazt írja a parancsikonokba. A Windows-ikon ICO, a fejléc megtartott referenciájú Tk PhotoImage. A natív ablakok és új párbeszédablakok ugyanazt az ikont öröklik. A PyInstaller az ICO-t a PE-erőforrásba, a PNG-ket és ICO-t az alkalmazás csomagjába teszi. A validátor az eredeti ikonképkockákkal és fájlokkal byte-szinten összeveti őket.

Az assetek helyét a csomag `__file__` útvonala határozza meg: ez forrásból és a PyInstaller ideiglenes kicsomagolási helyéről is helyes. A beállítás, output, Deno és FFmpeg útvonala továbbra is az írható `APP_DIR`-hez kötött. A logó cseréjéhez az eredeti `assets/logo.png`, a determinisztikus `scripts/generate_brand_assets.py` és a származtatott assetek együtt verziózandók.

A friss runtime-ról részletes lista és források a [kiadási jegyzetben](releases/v1.4.0_HU.md) vannak. A telepítő az `app/release-info.json` rögzített yt-dlp-verzióját hasonlítja az `_pydeps/yt_dlp/version.py` szövegéből olvasott verzióhoz; nem futtatja az override kódját. A régebbi/azonos/ismeretlen override egyedi nevű mentésbe kerül, az újabb aktív marad. A fájlcsere és az override mozgatása közös visszaállítható művelet; hibás visszaállítás esetén a helyreállító példányok megmaradnak. Az EXE és telepítési mappa technikai neve a korábbi telepítésekkel való együttműködés miatt változatlan.

## 1.4.1: Windows-címsor és Shell-ikon

Az `APP_NAME` a termék és indító neve (**YouTube Downloader**), a `WINDOW_TITLE` a natív ablak felirata (**Xefande's Vod Downloader**). A stabil AppUserModelID ettől független technikai azonosító. A főablak a közös alapikon mellett saját ikont is kap; így a `WM_GETICON` kérésre közvetlenül válaszol. A telepített parancsikon külön, verziózott forrásból másolt `YouTube-Downloader.ico` fájlra hivatkozik. A telepítő csak az alkalmazás tulajdonában levő linkeket módosítja, és célzott Shell-értesítést küld; nincs globális ikongyorsítótár-törlés vagy Explorer-újraindítás.

A Tk gyökér induláskor rejtett. A widgetfa és a valódi natív keret létrejötte után, még a megjelenítés előtt a `ui_theme.enable_dark_title_bar` a `GetAncestor(GA_ROOT)` keret-HWND-ra alkalmazza a sötét beállítást. A Win32-hívások pointerbiztos típusokat használnak; a helper visszaadja a HRESULT eredményeket. Azonnali keretfrissítés és a gyökér `Map` eseményének kezelése helyettesíti a 250/1000 ms-os késleltetett próbálkozásokat. A Windows 11 külön címsor- és szövegszínt is kap, a Windows 10 az immersive-dark beállítást használja.

A natív címsor ellenőrzéséhez teljes ablakkeretes kép kell: a korábbi kliensfelület-kép nem mutatta a Windows által rajzolt címsort. A tesztek a megjelenítés előtti és első `Map` állapotot, a renderelt Shell-ikonokat és az eredeti beállítások megőrzését ellenőrzik. Részletek: [1.4.1 kiadási jegyzet](releases/v1.4.1_HU.md).
