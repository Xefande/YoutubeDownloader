# YouTube Downloader felhasználói útmutató

[English guide](USER_GUIDE.md) · [AI, parancssor és MCP](AGENT_INTEGRATION_HU.md)

## Az első videó mentése

1. Másold ki egy saját vagy engedéllyel letölthető videó címét. Kattints a **Paste links** gombra. Több cím esetén mindegyik külön sorba kerüljön. A nyilvános videók általában bejelentkezés nélkül is elérhetők.
2. Első indításkor a program videót és hangot kér, legfeljebb 4K felbontásban, alapértelmezett hangsávval, bitrátakorlát nélkül, angol felirattal. Frissítéskor a mentett beállítások megmaradnak. A **Browse…** gombbal válaszd ki a célmappát.
3. A **Check download** gombbal előre ellenőrizheted az elérhető felbontást, a fájltípusokat és a hiányzó sávokat. Ilyenkor a program még nem ment médiafájlt. Ha másik linket vagy beállítást választasz, a korábbi tervet a **Previous download plan** felirat jelöli. A **Check download** ismételt megnyomásával kérhetsz új tervet. A gombok fölé vitt egérmutató rövid magyarázatot jelenít meg.
4. Indítsd el a mentést a **Download video** gombbal. Az **Open folder** megnyitja a célmappát. A **Jobs & files** ablakban tételenként ellenőrizheted az eredményt. Megszakításkor (**Cancel**) a már elkészült fájlok megmaradnak.

A sáv a letöltés indításakor rögtön mozog. Ha ismert az aktuális kimenethez szükséges adatmennyiség, a program együtt számolja a kép és a hang letöltött bájtjait. Előkészítéskor, átalakításkor vagy ismeretlen méretnél mozgó jelzés látszik százalék nélkül. Az **Activity** az aktuális sort frissíti, a végeredményt a **Jobs & files** mutatja.

## Hang, néma videó vagy felirat mentése

- **Audio only**. Az **Audio format** mezőben válassz hangformátumot, például MP3-at. Az **Audio track** mezőben nyelvet választhatsz. Egy konkrét hangsávhoz egyetlen címet adj meg. A **Scan tracks** listájában jelölj ki egy sort, majd kattints a **Use track** és a **Download audio** gombra.
- **Video only**. A program hangsáv nélkül menti a képet.
- **Subtitles**. Ezzel külön mentheted a feliratokat. Ha a videó mellé is kérsz feliratot, jelöld be az **Include subtitles** lehetőséget, majd a **+ Languages** gombbal válassz nyelvet.

A **Multiple tracks** gombbal ugyanabból a videóból több hangsávot is kiválaszthatsz. Több címnél a **More options → Advanced media settings…** ablakban add meg a nyelveket a kívánt sorrendben. Ha csak a médiafájlt kéred, kapcsold ki az **Include subtitles** lehetőséget. Ha bekapcsoltad a **Check only** módot, mentés előtt kapcsold ki az **Options active** alatt.

## Beállítások megőrzése

A **Profile** listában válaszd a **+ Add profile…** lehetőséget. Írd be a nevet, majd kattints a **Create profile** gombra. Állítsd be a formátumot és a nyelveket, végül kattints a **Save to profile** gombra. Saját profilhoz a **Settings → YouTube** lapon kapcsolhatsz YouTube-fiókot. A **Use YouTube account** kapcsoló csak ekkor jelenik meg. A `default` profil mindig bejelentkezés nélkül működik.

## Segítség és AI-kapcsolat

A **Guides** gombbal vagy az **F1** billentyűvel nyithatod meg a súgót. A **Command list** mind a 30 műveletet megmutatja. Az **AI & commands** a CLI és az MCP használatában segít. Az **Examples** gombbal a mintafájlokat érheted el.

- Az **AI command → Show AI file** gomb megmutatja a csatolható `AI_COMMAND.md` fájlt. A **Copy AI file** a teljes szövegét másolja. A futtatáshoz az asszisztensnek helyi terminálra vagy MCP-kapcsolatra van szüksége. A **Technical guide** részletesen ismerteti a működést.
- A **Copy AI instructions** gombbal a géphez igazított utasítást adhatod át a helyi asszisztensnek. Elsőként kérd meg, hogy sorolja fel az elérhető műveleteket.
- **MCP config**. Válassz a Codex, a VS Code és a JSON közül. Kattints a **Copy MCP config** gombra. A meglévő beállítások megőrzésével add hozzá a bejegyzést a helyi klienshez. Csatlakozás előtt ellenőrizd, melyik mappába engedélyezed a mentést.
- **Open guides folder**. Itt találod a továbbküldhető útmutatókat. Az **Open app folder** a telepített program mappáját nyitja meg.
