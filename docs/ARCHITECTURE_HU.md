# YouTube Downloader 1.5.1 architektúra

## Az 1.5.1 közös műveletei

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

A jóváhagyás beolvasáskor ellenőrzi a helyi fájl méretét és a YouTube-hatókört. A rendszer a védett rekordot a Windows-felhasználóhoz, az adatkönyvtárhoz, a stabil alkalmazáskönyvtárhoz és a telepítő által kezelt azonosítóhoz köti. A PyInstaller folyamatonkénti kibontási mappája nem része a kötésnek. A jogosultsági verzió külön változik a beállításfájl revíziójától. A kapcsolt feladat a munkamenet beolvasása és a végső közzététel előtt ismét ellenőrzi a hozzáférést. A leválasztás ugyanazzal a zárral kerül sorra, mint a végleges közzététel.

Az 1.5.1 működését a [technikai útmutató](TECHNICAL_GUIDE.md) és a [magyar kiadási jegyzet](releases/v1.5.1_HU.md) ismerteti. A letöltési folyamat korábbi változásait az [1.5.0 architektúra-vizsgálata](REFACTOR_AUDIT_1.5.0_HU.md) foglalja össze.
