# YTDownloader 1.5.0 – architektúra- és rendszertervezési audit

2026. november 30. A vizsgálat az 1.4.1b utáni `4d7f8f0` forrásállapotból indult. A belső repó tartalmazza a futó alkalmazást. A munkaterület gyökerében található a háromnyelvű webhely, a projektleírás és a függőségi gráf.

## A rendszer útja a felhasználótól a fájlig

A Tk főszála beolvassa a beállításokat, ellenőrzi a kérést és elmenti a választást. A háttérszál olvasózár alatt építi fel a letöltési tervet és futtatja a yt-dlp motort. A yt-dlp végzi a kibontást, az átviteleket és az archívum kezelését. Szükség szerint a csomagolt FFmpeg végzi az összeillesztést vagy a hangkonverziót. A szolgáltatás a végső fájlmozgatás után számolja az elkészült médiát. A Tk a munka eredményét, a folyamatjelzést és a naplót külön kezeli, így a zsúfolt napló mellett is megjelenik a befejezés vagy a hiba.

A rendszer tartós állapota a beállításfájl, a letöltések, a célmappához tartozó archívum és a felhasználói eszközfrissítés. Windows alatt az eszközök a program mellett találhatók. A macOS-előkészítés az alkalmazáscsomagot és a felhasználói állapotot külön könyvtárban tartja. Az alkalmazás egy gépen fut, és a rétegek közötti hívások helyiek. Az elérhetőség külső feltétele a videóforrás, illetve frissítéskor a csomagszolgáltató.

## Két nézőpont ugyanazokra a hibákra

| Súly | Terület | Architektúra-review | Rendszertervezési következmény és döntés |
| --- | --- | --- | --- |
| Magas | Telepítés és eszközcsere | A csere egy létező cél nevét ellenőrizte, a típusát nem minden ágon. | Egy `ffprobe.exe` nevű, saját fájlt tartalmazó könyvtár sikeres telepítéskor eltűnt. A telepítő és az eszközfrissítő előre ellenőrzi a cél típusát. Ütközéskor a korábbi adatok megmaradnak. |
| Magas | Köztes tároló régi indítói | A régi futtató törölt Python-fájlra mutatott. Az eltávolító önálló, rekurzív törlési útvonalat használt. | A régi eltávolító a telepítési könyvtárban tartott médiát is törölhette. A munkaterület átirányítói a belső indítót és a fájlokat név szerint kezelő telepítőt hívják. |
| Magas | Párhuzamos működés | A gombok tiltása egyetlen ablakra vonatkozott. Az eszközfájlok több folyamat között közösek. | Olvasózár védi a tervezéstől a motor lezárásáig tartó letöltést. A frissítő és a telepítő kizárólagos hozzáférést kér. Két olvasó dolgozhat egyszerre. Az ütköző művelet azonnal visszajelez, a folyamat kilépése feloldja a zárat. |
| Magas | Hangsávválasztás | A kodek- és nyelvpreferencia egymásba fonódott. A yt-dlp a már hangot tartalmazó videó miatt figyelmen kívül hagyhatta a hozzáadott hangsávot. | A valódi motor a próbában angol egybeszerelt videót választott a rendelkezésre álló magyar hang helyett. A kért nyelv ágán először külön video- és hangsávot, majd az adott nyelvű egybeszerelt fájlt keresünk. Utána következik az alapértelmezett nyelv. |
| Magas | Frissítések eredete és aktiválása | A Python-csomaghoz volt közzétett hash. A natív ZIP-eket az ellenőrzőösszeg nélkül dolgozta fel a frissítő. | Mindhárom komponens közzétett SHA-256-értéket igényel. A hibás komponens korábbi verziója megmarad, az eredmény komponensenként látszik. A motor cseréjekor az importált helyet, verziót és belépési pontot is ellenőrizzük. |
| Magas | Terjesztés | A validátor a kibontott mappát ellenőrizte. Az újraellenőrzés kihagyta az átadott ZIP-et és annak külső ellenőrzőösszegét. | A ZIP fájllistája, méretei és bájtjai is ellenőrzésre kerülnek. A validátor a forrásban rögzített kiadói tanúsítványhoz és eszközadatokhoz köt. Új verziókönyvtár csak a tényleges ZIP-ből végzett telepítési próba után jelenik meg. |
| Közepes | Feliratok | A végső átnevezés platformfüggően viselkedett foglalt célnévnél. | Egy már szerkesztett `-EN.vtt` fájl megőrzése elsőbbséget kap. A frissen letöltött felirat ütközésnél a saját nevén marad meg, és az alkalmazás figyelmeztet. |
| Közepes | Hosszú lejátszási listák | A szövegdoboz méretkorlátja mellett a munkaszálak naplósora korlátlanul nőhetett. | A felület 2000 várakozó üzenetet tart meg, és jelzi a kihagyott üzenetek számát. Egy lekérdezés legfeljebb 100 üzenetet vesz át és egyetlen Tk-beillesztést végez. A befejezési esemény külön jut el a felülethez. |
| Közepes | Migráció és visszajelzés | Hiányos macOS-konfiguráció javításakor eltérhetett a célmappa az első indításétól. A mappanyitás elnyelte az operációs rendszer hibáját. | Az új és a hiányos konfiguráció ugyanazt a platformalapértéket kapja. A megadott mappa és a haladó beállítások megmaradnak. A mappaindítás hibája bekerül a naplóba. |

## Tesztelési stratégia

- A kiinduló 104 teszt átment a kiadási Python-környezetben. A munkaterületből dokumentált alapértelmezett parancs a gép egyébként telepített motorját választotta, és eredetellenőrzési hibával állt le. A futtató most a kifejezetten választott interpreter, az aktív virtuális környezet, majd a projekt kiadási környezete sorrendben választ.
- A formátumteszt a telepített yt-dlp valódi választóját futtatja. A letöltési integrációs tesztek két nyelvű feliratot, részleges sikert, archívumot, próbaüzemet és megszakítást vizsgálnak.
- Ugyanazon szabadon terjeszthető film élő próbájában a korábbi motor letöltött egy fájlt, és formátumelérhetőségi figyelmeztetéseket adott. A 2026.11.23-as motor friss célmappába 55 300 544 bájtos, 854 × 480 képpontos H.264/AAC videót töltött le. A szolgáltatás sikerrel zárt, az ismétléskor az archívum kihagyta a filmet. Egy további formátum kodekjére az alacsonyabb szintű parser külön konzolfigyelmeztetést írt. [A Blender eredeti tesztforrása](https://www.youtube.com/watch?v=YE7VzlLtp-4)
- A folyamatközi teszt valódi Windows PowerShell-telepítőt indít egy tesztfolyamatban tartott olvasózár mellé. További próbák zárolt binárist, célmappaütközést, hibás frissítést és visszaállítást fednek le. A tesztprofilok elkülönülnek a felhasználó telepítésétől.
- A kiadási tesztek megváltozott ZIP-tartalmat, ismétlődő bejegyzést, hibás SHA-256-fájlt, ütköző kiadási nevet és eltérő tanúsítványt is ellenőriznek.
- A build előtti vizsgálat a telepítési alapkonfigurációt a modellhez, a natív eszközöket a rögzített hashekhez méri. A régi alkalmazás-EXE kihagyható. A forrásból futtatott példány saját konfigurációt használhat, például eltérő feliratnyelvet és felbontást.
- A kiadási folyamat a ZIP-ből telepített, aláírt programmal helyi HTTP-forrásról médiát tölt le, MP3-at készít, az eredményt FFprobe-bal ellenőrzi, megismétli a letöltést és megnyitja a Tk-felületet. A telepítés, rátelepítés és eltávolítás eredményét a ZIP melletti `-smoke.json` a forráscommithoz és a ZIP hashéhez köti.
- A webhely saját ellenőrzése lefedi az EN/HU/DE navigációt, a letöltési hivatkozást, a támogatási felületet, a mobilnézeteket és az átirányítási modellt. A gyökérben lévő grafikai munkafájlok a webes kiadási könyvtáron kívül kapnak helyet.

## Megőrzött döntések és nyitott határok

**Tárolók.** A gyökér Git-indexében a `YoutubeDownloader` egy gitlink, a hozzá tartozó `.gitmodules` hiányzik. A köztes repó a teljes belső forrást követetlen könyvtárnak látja. A build ezért a tiszta belső Git-munkafát és a teljes commitazonosítót követeli meg. A három réteg történetének egyesítése külön migrációt igényel.

**Fájlműveletek.** Az azonos verziójú példányok tiszteletben tartják az eszközzárat. Régebbi futó példányt frissítés előtt továbbra is be kell zárni. Az archívum egy célmappán belül közös a videó- és hangexporthoz. Külön exporthoz külön célmappa használható. A váratlan áramkimaradás utáni automatikus tranzakció-helyreállítást a csomag nem valósítja meg.

**Külső szolgáltatások.** A letöltés függ a videó elérhetőségétől és a szolgáltató aktuális formátumaitól. A determinisztikus próbákhoz helyi médiaforrás tartozik. A frissítések hashét a szolgáltatók HTTPS-kapcsolaton teszik közzé. Az önaláírt Xefande-tanúsítvány nyilvános része megtalálható a Windows-csomagban. A Windows bizalmi állapota ettől külön vizsgálható.

**Platform és publikálás.** A kiadás célplatformja Windows x64. A macOS-előkészítés ugyanazt a belépési pontot és alkalmazáspróbát használja. Az ARM-csomaghoz a megfelelő Homebrew FFmpeg-verzió és a hozzá tartozó könyvtárak kellenek. A natív macOS-indítást és az Apple-aláírást Windows alatt nem lehet igazolni. A helyi alkalmazáskiadás, a GitHub-közzététel és az FTP-feltöltés külön műveletek.
