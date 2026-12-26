# YouTube Downloader felhasználói útmutató

[English guide](USER_GUIDE.md) · [AI, parancssor és MCP](AGENT_INTEGRATION_HU.md)

## Az első videó mentése

1. Másold ki egy saját vagy engedéllyel letölthető videó címét. Kattints a **Paste links** gombra. Több cím esetén mindegyik külön sorba kerüljön. A nyilvános videók általában bejelentkezés nélkül is elérhetők.
2. Első indításkor a program videót és hangot kér, legfeljebb 4K felbontásban, alapértelmezett hangsávval, bitrátakorlát nélkül, angol felirattal. Frissítéskor a mentett beállítások megmaradnak. A **Browse…** gombbal válaszd ki a célmappát.
3. A **Check download** gombbal előre ellenőrizheted az elérhető felbontást, a fájltípusokat és a hiányzó sávokat. Ilyenkor a program még nem ment médiafájlt. Ha másik linket vagy beállítást választasz, a korábbi tervet a **Previous download plan** felirat jelöli. A **Check download** ismételt megnyomásával kérhetsz új tervet. A gombok fölé vitt egérmutató rövid magyarázatot jelenít meg.
4. Indítsd el a mentést a **Download video** gombbal.

### Saját privát videó mentése az eredeti fájlból

A Windows-alkalmazás önállóan működik. A használatához nincs szükség Codexre, AI-asszisztensre vagy AI-előfizetésre.

1. Válaszd a feltöltő csatornához kapcsolt személyes profilt, és illeszd be egy saját privát videód linkjét. A **Check download** csak a csatorna engedélyét használja. Megmutatja az eredeti felbontást, ha az adat elérhető. Ekkor még nem indul export.
2. Válassz **Video + audio** vagy **Video only** módot, MP4 vagy MKV formátumot, felbontási korlátot és célmappát. Kattints a **Download video** gombra. Ha megjelenik az **Enable private originals** kérés, a Chrome-ban ugyanazzal a Google-fiókkal hagyd jóvá a külön Google Data Portability engedélyt, amellyel a csatornát kapcsoltad. A letöltés jóváhagyás után automatikusan folytatódik.
3. Az engedélyt előre is megadhatod a **Settings → YouTube** lapon. Jóváhagyás előtt nézd meg, milyen időtartamot kínál a Google. Lejárat után itt újíthatod meg a kapcsolatot. Ha a Google meghíváshoz köti a belépést, meghívott fiókot válassz. A CLI és az MCP használatát külön-külön engedélyezd a beállításokban.

**Vegyes lista.** Összekapcsolt csatornával nyilvános videókat és saját privát feltöltéseket együtt is megadhatsz. A program indítás előtt ellenőrzi, mely privát videók tartoznak a csatornához. Ha szükséges, egyszer kér engedélyt a privát eredetikhez, majd automatikusan elindítja a megadott listát. Érvényes engedéllyel egyetlen linknél és vegyes listánál is újabb bejelentkezés nélkül menti a Google által elérhetővé tett, azonosított eredetit. Más csatorna privát videójának hibája mellett a többi letöltés folytatódhat. Az engedély nem ad nézői hozzáférést korhatáros nyilvános videókhoz.

A megfelelő engedélyekkel a CLI `download` parancsában ismételd meg a `--url` kapcsolót, MCP-n pedig a `ytd_download_batch` műveletnek add át az `urls` listát.

A Google a szerverén **az összes privát feltöltésedből** készíthet archívumot. Ez időbe telhet. Az alkalmazás beolvassa a fájljegyzéket, és csak a linkhez tartozó videófájlt tölti le. Ha a fájlt nem lehet egyértelműen azonosítani vagy külön lekérni, az átvitel leáll. A mentés eredményét a feladat állapotánál ellenőrizd.

A program a megadott felső határon belül elérhető legnagyobb felbontást menti. Csak a korlát felett csökkenti a felbontást, kisebb képet sosem nagyít fel. Ha a forrásnál nagyobb pontos felbontást kérsz, a program hibát jelez. A **Video + audio** megőrzi az eredeti hangot, ha van. Az igazoltan néma videót figyelmeztetéssel, hang nélkül menti. Ha kötelezően kértél egy hiányzó hangsávot, a mentés leáll. Hiányzó opcionális feliratnál a videó részleges eredményként menthető.

Kapcsolt csatornánál a **Download my upload** gomb rejtve marad. A kézi Studio-mentést olyan személyes Windows-profilban érheted el, amelyhez nincs csatorna kapcsolva.

## Saját feltöltés mentése Windows alatt

A Chrome-ban válaszd ki a feltöltő csatornát. Az alkalmazásban válassz csatorna nélküli személyes profilt, illessz be egy videólinket, add meg a célmappát és kattints a **Download my upload** gombra. A **Download video** nem indít automatikus Studio-letöltést.

A letöltés indulásáig hagyd elöl a Studio lapját. A Chrome a Windows Letöltések mappájába vagy a kiválasztott célmappába mentsen az eredeti néven. Közben ne indíts másik letöltést. A program ellenőrzi az új MP4-et, majd szükség esetén a célmappába másolja. A böngésző példánya megmarad. A minőséget és a hangsávot a Studio határozza meg. A szokásos felirat-, minőség- és formátumbeállítások erre a gombra nem vonatkoznak. A **Check my upload** csak ellenőrzi a lehetőséget. [A YouTube letöltési korlátai](https://support.google.com/youtube/answer/56100?hl=hu).

**YouTube offline** gomb jelenhet meg Windows alatt, ha egyetlen videóra életkor-ellenőrzést kér a YouTube. A program megvizsgálja, hogy a bejelentkezett fióknak a videónál elérhető-e a YouTube saját offline mentése a Chrome-ban. A minőséget szükség esetén a böngészőben válaszd ki. Az offline videó a YouTube-on belül nézhető meg, külön MP4 nem készül. A program nem vesz előfizetést és nem igazolja helyetted az életkorodat.

**Letöltési hozzáférés.** A csatorna kapcsolásával ellenőrizheted, melyik csatornát választottad. A hagyományos letöltőmotor fiókkal végzett letöltéseihez külön jóváhagyott munkamenet kell. Az **Advanced** alatt kattints a **Set up download access → Choose session file (.txt)** gombra. Válaszd ki a saját, már meglévő, engedéllyel használható helyi Netscape formátumú munkamenetfájlodat, amely csak YouTube-adatokat tartalmaz. Védd az eredeti fájlt. A munkamenet a megjelenített csatornáétól eltérő fiókhoz is tartozhat. Jóváhagyás előtt ellenőrizd az engedélyeket. A **Disconnect** gombbal visszavonhatod a mentett munkamenetet és az engedélyeit.

**Melyik böngészőben nyílik meg a videó?** A főablakban a **Watch on YouTube** gomb egyetlen érvényes, támogatott YouTube-videónál jelenik meg. Az **Advanced → Open video links in** alatt választhatsz az **Automatic**, **Default browser** (a Windows alapértelmezése), **Chrome** és **Edge** lehetőségek közül. Az alapértelmezett **Automatic** a legutóbb aktív támogatott Chrome- vagy Edge-ablakot használja, ha elérhető. Egyébként a Windows alapértelmezett böngészője nyílik meg. Több Chrome-profil esetén az **Automatic** csak akkor céloz meg egy normál profilt, ha a Windows adataiból egyértelműen azonosítható. Ellenőrizd a fiókot a YouTube oldalán. A **Save choices** vagy a **Save** gomb menti a változtatást. Ez a beállítás a videó megnyitására vonatkozik. A Google-bejelentkezés mindig a Chrome-ban indul.

**Másik csatorna korhatáros videója.** Ha engedélyed van a mentésre, válassz jóváhagyott letöltési hozzáféréssel rendelkező személyes profilt. Kapcsold be a **Use YouTube account** jelölést, majd kattints a **Download video** gombra. Ha a YouTube átadja a kért sávokat, a letöltés további életkori kérdés nélkül folytatódik. Ha vendégként indítottad a letöltést, és a YouTube minden beküldött linket korhatár miatt utasított el, a **Use account & retry** a profilhoz mentett letöltési munkamenettel próbálkozik újra, ha van ilyen. A **Download access** megnyitja a beállításokat. A Chrome-ban működő lejátszás és a Google-csatorna igazolása önmagában nem ad letöltési hozzáférést.

**Jóváhagyás előtt** ellenőrizd a profilt, a kérelem forrását és azonosítóját. A CLI és az MCP számára külön engedélyezheted a használatot és a leválasztást. A függő kérelem a létrehozásától számított tíz percig érvényes. A **Test connection** ellenőrzi a mentett munkamenetet. A **Reject** gombbal elutasíthatod a függő kérelmet. Jelszót, kódot, munkamenetadatot és útvonalat ne adj meg beszélgetésben, parancsban vagy naplóban.

A `default` profil mindig vendégként működik. Windows 11-en a 22000-es buildtől a **Settings → Profiles → Enable Windows Hello** gombbal bekapcsolhatod a saját profil megnyitásának védelmét az asztali alkalmazásban. A CLI és az MCP engedélyei ettől függetlenek.

Ha a YouTube az életkorod igazolását kéri, kattints a **Verify age on Google** gombra. A [Google oldalán](https://myaccount.google.com/age-verification) a letöltéshez használt fiókot válaszd. Az adataidat közvetlenül a Google kezeli. Az oldal megnyitása önmagában nem ad letöltési engedélyt.

Ha a YouTube vendégként minden linket korhatár miatt utasított el, a **Retry with account** gombbal újra ellenőrizheted a személyes profilod letöltési jogosultságát. Érvényes letöltési munkamenet hiányában az alkalmazás megáll. Ilyenkor nem küld újabb vendégkérést. Vegyes eredményű listából csak a sikertelen linkeket küldd be újra. A YouTube dönti el, mely sávok érhetők el.

A CLI és az MCP korhatár miatti `AUTH_REQUIRED` hiba esetén az `error.action` mezőben adja meg a linket. Az asszisztens várja meg, amíg befejezed az igazolást. Az ismételt kérésnél CLI-ben a `--require-account`, MCP-ben a `"require_account": true` beállítással kizárhatod a vendégként indított letöltést.

Letöltéskor kapcsold be a **Use YouTube account** lehetőséget. Ha csak kapcsolt fiókkal szeretnél letölteni, a CLI-ben add meg a `--profile editor --require-account` kapcsolókat, az MCP-ben pedig a `{"profile":"editor","require_account":true}` paramétereket.

## Segítség és AI-kapcsolat

A **Guides** gombbal vagy az **F1** billentyűvel nyithatod meg a súgót. A **Command list** mind a 30 műveletet megmutatja. Az **AI & commands** a CLI és az MCP használatában segít. Az **Examples** gombbal a mintafájlokat érheted el.

- Az **AI command → Show AI file** gomb megmutatja a csatolható `AI_COMMAND.md` fájlt. A **Copy AI file** a teljes szövegét másolja. A futtatáshoz az asszisztensnek helyi terminálra vagy MCP-kapcsolatra van szüksége. A **Technical guide** részletesen ismerteti a működést.
- A **Copy AI instructions** gombbal a géphez igazított utasítást adhatod át a helyi asszisztensnek. Elsőként kérd meg, hogy sorolja fel az elérhető műveleteket.
- **MCP config**. Válassz a Codex, a VS Code és a JSON közül. Kattints a **Copy MCP config** gombra. A meglévő beállítások megőrzésével add hozzá a bejegyzést a helyi klienshez. Csatlakozás előtt ellenőrizd, melyik mappába engedélyezed a mentést.
- **Open guides folder**. Itt találod a továbbküldhető útmutatókat. Az **Open app folder** a telepített program mappáját nyitja meg.
