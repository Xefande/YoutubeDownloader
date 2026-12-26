# YouTube Downloader 1.5.12 · Google-bejelentkezés kiadóknak

A kiadó a Windows-telepítő készítésekor adja meg a dedikált asztali OAuth-klienst. A bejelentkezés a felhasználó gépén indul. A Chrome a Google válaszát az ugyanott futó alkalmazás ideiglenes `http://127.0.0.1:<port>/` címére adja vissza. A portot a Windows választja. Nincs központi bejelentkezési szerver, kinyitandó routerport vagy gépenkénti API-beállítás. A Google és a YouTube eléréséhez internet kell.

A [Google nyilvános alkalmazásellenőrzése](https://developers.google.com/identity/protocols/oauth2/production-readiness/brand-verification) külön folyamat. A kiadó igazolja a webhelye domainjét, és az alkalmazás oldaláról ugyanazon a domainen elérhető adatkezelési tájékoztatóra hivatkozik. A meglévő webhely megfelelhet, ha eleget tesz ezeknek a feltételeknek.

## Egyszeri beállítás a kiadó gépén

1. Nyisd meg a [Google Cloud projektválasztót](https://console.cloud.google.com/projectcreate) a saját fejlesztői fiókoddal. Hozz létre egy projektet a YouTube Downloader számára, vagy válassz meglévőt. Minden további lépésnél ugyanaz a projekt legyen kiválasztva.
2. Engedélyezd a [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) és a [Data Portability API](https://console.cloud.google.com/apis/library/dataportability.googleapis.com) szolgáltatást ugyanabban a projektben.
3. A [Google Auth Platform](https://console.cloud.google.com/auth/overview) beállításainál add meg az alkalmazás nevét és a kapcsolattartási adatokat. Külső teszteléshez válaszd az **External** lehetőséget. Az [Audience](https://console.cloud.google.com/auth/audience) oldalon vedd fel a tesztelő fiókodat a **Test users** listába.
4. A [Data Access](https://console.cloud.google.com/auth/scopes) alatt vedd fel a `https://www.googleapis.com/auth/youtube.readonly` és a `https://www.googleapis.com/auth/dataportability.youtube.private_videos` jogosultságot. A [Google előírása](https://developers.google.com/data-portability/user-guide/configure-oauth) szerint a program külön engedélykéréseket indít.
5. A [Clients](https://console.cloud.google.com/auth/clients) oldalon válaszd a **Create client → Desktop app** lehetőséget. Töltsd le a JSON-fájlt, és tartsd a projektkönyvtáron kívül. Ne küldd el üzenetben, és ne töltsd fel GitHubra.

## Kiadói próba a telepítő elkészítése előtt

Az alkalmazás forrásmappájában futtasd az alábbi parancsot a saját, megbízható Desktop kliensed fájljával.

```powershell
.\.venv-release\Scripts\python.exe -B .\scripts\try_google_signin.py "D:\PublisherInputs\desktop.json"
```

Az ideiglenes tesztablak ugyanazt a bejelentkezési felületet használja, mint az alkalmazás. A Chrome csak a **Continue with Google** gomb megnyomásakor indul. Jóváhagyás után ellenőrizd a nevet, majd kattints a **Check channel** gombra. Az ablak bezárásakor a helyi tesztprofil törlődik. A Google oldalán az engedély megmaradhat. A telepített példány profiljai változatlanok maradnak. A `--check` kapcsoló csak a fájl formátumát ellenőrzi, bejelentkezést nem indít.

### Ha elakad a próba

- **A Google nem engedi a belépést.** Ellenőrizd, hogy a Chrome-ban kiválasztott Google-fiók szerepel-e a projekt **Audience → Test users** listáján. Márkafióknál a kezelő Google-fiókot kell felvenni. A Chrome-profil neve önmagában nem azonosítja a Google-fiókot.
- **A Google figyelmeztetést jelenít meg.** Tesztüzemben ez várható. Csak akkor hagyd jóvá a kérést, ha felismered a saját alkalmazást, és kizárólag a YouTube-adatok olvasását kéri.
- **Bezártad a Chrome-lapot, vagy a Google új belépést kér.** A letöltő időkorlát nélkül vár a döntésedre, amíg a profil YouTube-lapja nyitva van. Kattints a **Cancel**, majd a **Continue with Google** vagy a **Reconnect** gombra. A visszatérési URL-t ne másold ki és ne küldd el.
- **Egy hét múlva újra be kell lépni.** Külső, **Testing** állapotú projektnél a YouTube-olvasási engedély és a frissítési token a jóváhagyás után hét nappal lejár. Tartós helyi profilban ilyenkor a **Reconnect** gombbal kérhetsz új engedélyt. [A Google tesztüzemének szabályai](https://support.google.com/cloud/answer/15549945)

A sikeres próba jele a **Verified channel** felirat a megfelelő csatornanévvel. A fiókválasztó megjelenése és a böngésző visszatérési oldala önmagában még nem igazolja a mentést.

## A beállított csomag ellenőrzése

Válassz saját profilt, majd nyisd meg a **Settings → YouTube** lapot. A felhasználónak nincs szüksége Google Cloud-projektre.

A saját privát eredetikhez engedélyezd a Google Data Portability API-t is a projektben. A program külön jóváhagyást kér a `https://www.googleapis.com/auth/dataportability.youtube.private_videos` jogosultsághoz. A csatorna és az átvitel engedélyezésekor ugyanazt a Google-fiókot válaszd. A meghívásos hozzáférés továbbra is érvényes.

1. Kattints a **Continue with Google** gombra. A bejelentkezés mindig a Chrome-ban indul. A telepítő tartalmazza az alkalmazás regisztrációját. A csatorna kapcsolásához nincs szükség fejlesztői fiókra, JSON-ra vagy munkamenetfájlra. A **Google sign-in is limited to invited accounts.** üzenet esetén meghívott Google-fiókot válassz.
2. Válaszd ki a fiókodat a Chrome-ban, majd hagyd jóvá a Google oldalán az offline hozzáférést az olvasási jogosultsággal (`youtube.readonly`) a későbbi ellenőrzésekhez. A Chrome a saját gépeden nyitott ideiglenes címre (`127.0.0.1`) tér vissza. Várd meg a **Verified channel** jelzést a beállítások között. A **Cancel** gombbal megszakíthatod a bejelentkezést. Ha a YouTube pontosan egy csatornát igazol vissza, a program a profil Windows DPAPI-val védett tárolójába menti a csatorna azonosítóját, nevét és az OAuth-klienshez kötött frissítési tokent. A hozzáférési tokent csak a memóriában kezeli.
3. A **Check channel** gombbal bármikor ellenőrizheted a YouTube-on ugyanazt a csatornát, a program újraindítása után is. Ha az engedély lejárt, vagy egy régebbi verzió csak a csatorna adatait mentette, a **Reconnect** gombbal kapcsolódhatsz újra. Ehhez beállított Google-kliens szükséges.
4. Az **Unlink channel** törli a csatorna helyi adatait és a frissítési tokent. A Chrome-ban bejelentkezve maradsz, és a Google oldalán megmarad az alkalmazásnak adott engedély.

A csatorna kapcsolása önmagában nem ad letöltési hozzáférést, sem CLI- vagy MCP-engedélyt.

Saját privát feltöltéshez válaszd az **Enable private originals → Allow export with Google** műveletet. A letöltő a Google exportengedélyét a profil védett helyi tárolójába menti. Ehhez nem kell munkamenetfájl. A Google távoli archívuma az összes privát feltöltést tartalmazhatja. Az alkalmazás csak a jegyzéket, az azonosításhoz szükséges adatokat és az egyértelműen azonosított videót kéri le.

A nézőként végzett letöltéshez tartozó külön munkamenet és a CLI, illetve az MCP engedélyei a [felhasználói útmutatóban](USER_GUIDE_HU.md) szerepelnek. Az [életkor-igazolásról](https://support.google.com/youtube/answer/10070779?hl=hu) a YouTube dönt. Az igazolást a fiók tulajdonosa végzi.

## A telepítő próbája

A `-GoogleAudience Testing` tesztcsomagot jelöl. A [tesztelőket a Google kezeli](https://support.google.com/cloud/answer/15549945). A kapcsoló nem módosítja a Google Cloud projektet.

```powershell
.\scripts\build_release.ps1 -SigningCertificateThumbprint $thumbprint -PublicGoogleDesktopClient "D:\PublisherInputs\test-desktop.json" -GoogleAudience Testing -OutputDirectory "D:\Releases\Test-1.5.12"
```

A kiadási ellenőrzés a becsomagolt adatot összeveti a bemenettel, majd üres alkalmazásadatokkal, a végleges telepítőből is ellenőrzi a YouTube-lapot. A helyi HTTP-visszatérés, a PKCE-kihívás ellenőrzése, a mentés, az újraellenőrzés és a leválasztás része a próbának. A böngésző és a Google hálózati válasza szimulált. Külön élő próba szükséges az adott kiadás Google-jogosultságának igazolására.

## Nyilvános kiadás előtt

Használj [külön éles projektet](https://developers.google.com/identity/protocols/oauth2/policies), ellenőrizd a YouTube-olvasási jogosultság engedélyezését, és rendezd a [YouTube API fejlesztői szabályzatának](https://developers.google.com/youtube/terms/developer-policies) feltételeit. A szabályzat a videók letöltéséhez előzetes írásbeli YouTube-jóváhagyást ír elő az API-kliens számára. A felhasználó hozzájárulása és az OAuth-ellenőrzés ezt nem váltja ki. A nyilvános teszt előtt használj saját, engedélyezett próbavideót és egy olyan Google-fiókot is, amely nem szerepelt a tesztelői listán.


A terjesztéshez jóváhagyott asztali klienssel építs új csomagot. Kövesd a [Google ellenőrzési követelményeit](https://developers.google.com/identity/protocols/oauth2/production-readiness/sensitive-scope-verification) és a [technikai útmutatót](TECHNICAL_GUIDE.md). A csomagba kerülő mindkét kliensmező kiolvasható. A kiadási parancsot tiszta munkafából, új kimeneti könyvtárral futtasd, a saját tanúsítványod ujjlenyomatával.

```powershell
.\scripts\build_release.ps1 -SigningCertificateThumbprint $thumbprint -PublicGoogleDesktopClient "D:\PublisherInputs\production-desktop.json" -GoogleAudience Production -OutputDirectory "D:\Releases\Production-1.5.12"
```

[Google asztali OAuth](https://developers.google.com/identity/protocols/oauth2/native-app) · [YouTube csatorna lekérdezése](https://developers.google.com/youtube/v3/docs/channels/list)
