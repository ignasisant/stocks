"""The legal pages: privacy policy and terms of use, served as static HTML.

Same delivery as the landing (see `server.py`): plain documents, one per
language via `?lang=es`. The copy lives here rather than in the
locale JSON because it is page-length prose that changes as a unit — a stamped
`LAST_UPDATED` date and two parallel translations are easier to keep honest in
one file than sprayed across catalogs.

The one line that matters most legally — this is not investment advice — also
lives in the landing footer (landing.footer_disclaimer) and is restated here
in full.
"""

from __future__ import annotations

from string import Template

from stocks.i18n import DEFAULT_LANG, LANGUAGES
from stocks.web import csp, ds
from stocks.web.markup import esc

PATH_PRIVACY = "/legal/privacy"
PATH_TERMS = "/legal/terms"

LAST_UPDATED = "2026-12-27"

_CONTACT = "soporte@mybrainstock.com"

# ------------------------------------------------------------------- copy
# {doc: {lang: (title, [(heading, [paragraphs...]), ...])}}

_PRIVACY = {
    "en": (
        "Privacy policy",
        [
            ("What this is", [
                "MyBrainStock is a source-available, non-commercial portfolio tracker "
                "operated by an individual. This page explains what data the "
                "hosted app stores and why. Questions and requests: write to "
                f"{_CONTACT}.",
            ]),
            ("Data we store", [
                "Account identity: when you sign in with Google we receive your "
                "email address, display name and profile picture. The email "
                "keys your data folder; nothing else is read from your Google "
                "account. If you give them in the first-run questions, we also "
                "store the name you want to be called and your date of birth.",
                "Your data: the watchlist, imported transactions, preferences "
                "and assistant conversations you create in the app. They are "
                "stored in a private object-storage bucket and are never "
                "visible to other users.",
                "Server logs: page views and errors, tagged with a pseudonymous "
                "account slug, kept for about 30 days for debugging. That "
                "includes errors your browser hits in the app: the error, the "
                "screen and where in our code it happened, with emails and "
                "numbers masked. Periodic "
                "backups of the storage bucket are kept for about 30 days.",
                "Import diagnostics: when a broker statement fails to import we "
                "record its shape — column headings, file type, encoding and "
                "the reasons rows were rejected — so the importer can be fixed. "
                "Values are masked before they are stored (a date becomes "
                "99-99-9999, an amount 9.999,99). If you are signed in, the "
                "file that failed is also kept, encrypted, for 15 days so the "
                "importer can be fixed against it, then deleted; it is not in "
                "backups, and deleting your account deletes it. A file that "
                "imports fine is kept the same way only if you send it with "
                "a problem report from the assistant; otherwise it is never "
                "kept.",
            ]),
            ("Bank connection (optional)", [
                "You can connect a bank account so the app can reconcile the "
                "money that moved in and out against what your broker "
                "reported. It is off unless you turn it on, it covers only "
                "the accounts you authorise, and while the connection runs in "
                "restricted mode it is offered to a small allowlist of "
                "accounts. If you never connect a bank, nothing in this "
                "section applies to you.",
                "The connection is made through Enable Banking Oy, a Finnish "
                "account information service provider authorised under PSD2, "
                "which holds the regulated link to your bank. You authenticate "
                "on your bank's own pages: this app never sees your bank "
                "credentials. The access is read-only account information — "
                "no payment can be initiated and no money can be moved.",
                "What is stored: the bank's name, an opaque session handle, "
                "the date the consent expires and, for each account you "
                "authorise, its name, currency and masked number "
                "(ES12 ···· 3456 — the full IBAN is never written to disk) "
                "together with the balances last read and when they were "
                "read. It lives in your own private data folder with the rest "
                "of your data, and no other user can see it.",
                "A consent lasts up to 180 days and usually less, depending "
                "on your bank. You can withdraw it at any time from the Bank "
                "page (Disconnect, which also ends the session at Enable "
                "Banking) or from your own bank's app. Deleting your account "
                "removes the connection along with everything else.",
            ]),
            ("AI apps you connect (optional)", [
                "You can connect an AI app of your own, such as Claude or "
                "ChatGPT, so it can answer about your portfolio (Settings → "
                "MCP). Nothing is shared this way until you connect an app "
                "and press Allow. If you never do, nothing in this section "
                "applies to you.",
                "What the app can read: your positions, transactions and "
                "watchlist; performance, dividends, fees, risk and your tax "
                "report; your investor profile, plan, rules and decision "
                "journal; what you asked the assistant to remember; your "
                "alerts, settings and notification history; and market data. "
                "MyBrainStock does not send it your name, email address, date "
                "of birth or Google sign-in, but it does send notes you wrote "
                "yourself, with whatever they say.",
                "It can only read unless you also tick the box that lets it "
                "make changes. With that permission it can edit your "
                "transactions, watchlist, alerts, rules, memory and settings. "
                "It can never delete your account.",
                "What the app asks for goes to the company that runs it, "
                "which handles it under its own privacy policy and your "
                "settings there. That can include keeping it or using it to "
                "train models, so check before you connect. We do not control "
                "that company, and disconnecting does not delete what it "
                "already received.",
                "What we store: the app's name, the address it returns to, "
                "the permissions you gave, the dates and the email of your "
                "account. Access keys are kept only as a hash. The server "
                "logs note which function was used and whether it worked, "
                "never your conversation with the app.",
                "A connection ends after 30 days without use, and after 180 "
                "days at most. You can revoke it at any time in Settings → "
                "MCP and the app loses access at once. Signing out does not "
                "disconnect it; deleting your account does.",
            ]),
            ("Cookies", [
                "One first-party cookie (ts_guest) remembers that you chose to "
                "look around the app with sample data, so you are not sent "
                "back to the presentation page. Signing out clears it. "
                "Signing in sets the session cookies "
                "the login needs. There are no advertising or cross-site "
                "tracking cookies and no third-party analytics.",
            ]),
            ("Third parties", [
                "Market data is fetched from public market-data providers; "
                "those requests carry ticker symbols, never your identity.",
                "If you use the AI assistant, the text of your messages (plus "
                "the portfolio context needed to answer) is sent to the "
                "configured model provider for that reply. If you bring your "
                "own API key it is stored encrypted.",
                "To find the assistant's mistakes, its answers are checked "
                "automatically: whether their figures appear in what the "
                "assistant was given, and whether your next message says an "
                "answer was wrong. Some answers of the built-in assistant "
                "(never one written with your own API key) are also scored "
                "1 to 5 by a model of the same providers that answer it. When "
                "the assistant cannot answer because the app lacks a feature "
                "or the help on one, it notes in a few words what was missing "
                "(never your words or figures), so we know what to build. "
                "Only the counts, the scores and that note are logged, with a "
                "reference to the answer, never its words. When they point "
                "to a mistake, we may "
                "read that question and answer in your stored conversations "
                "(kept 30 days) to fix the assistant.",
                "When you rate an answer with 👍 or 👎, that question, the "
                "answer and the last few messages before it are kept with the "
                "vote, to fix the assistant, and deleted after 30 days.",
                "If you turn on notifications, each device's push subscription "
                "(its browser push address and keys) is stored so the "
                "notifications you enabled can be sent to it; switching them "
                "off removes it.",
                "If you connect a bank, the request goes to Enable Banking Oy, "
                "the authorised account information provider named above; your "
                "bank data is never shared with anyone else.",
                "Your data is never sold and never used for advertising.",
            ]),
            ("Your rights and deletion", [
                "You can download everything the account holds — ledger, "
                "watchlist, settings, conversations, memories and the "
                "decision journal — as one zip from Settings → Preferences → Data and "
                "account → Download your data.",
                "You can delete your account and all stored data yourself "
                "from Settings → Preferences → Delete account. Deletion removes "
                "your data folder and its cloud copies; log lines and backup "
                "snapshots expire on their own schedule (about 30 days).",
            ]),
        ],
    ),
    "es": (
        "Política de privacidad",
        [
            ("Qué es esto", [
                "MyBrainStock es un rastreador de carteras de código público y "
                "sin ánimo comercial, operado por un particular. Esta página "
                "explica qué datos almacena la app y por qué. Preguntas y "
                f"solicitudes: escribe a {_CONTACT}.",
            ]),
            ("Datos que almacenamos", [
                "Identidad de la cuenta: al iniciar sesión con Google recibimos "
                "tu correo, tu nombre y tu foto de perfil. El correo identifica "
                "tu carpeta de datos; no se lee nada más de tu cuenta de Google. "
                "Si los indicas en las preguntas iniciales, guardamos también "
                "el nombre con el que quieres que te llamemos y tu fecha de "
                "nacimiento.",
                "Tus datos: la watchlist, las transacciones importadas, las "
                "preferencias y las conversaciones con el asistente que crees "
                "en la app. Se guardan en un bucket privado de almacenamiento "
                "de objetos y ningún otro usuario puede verlos.",
                "Registros del servidor: páginas vistas y errores, etiquetados "
                "con un identificador seudónimo de cuenta, conservados unos "
                "30 días para depuración. Incluyen los errores que tu navegador "
                "encuentra en la app: el error, la pantalla y el punto de "
                "nuestro código donde ocurrió, con correos y cifras "
                "enmascarados. Las copias de seguridad periódicas "
                "del bucket se conservan unos 30 días.",
                "Diagnósticos de importación: cuando un extracto de bróker "
                "falla al importarse registramos su forma —nombres de columna, "
                "tipo de fichero, codificación y los motivos por los que se "
                "descartaron filas— para poder arreglar el importador. Los "
                "valores se enmascaran antes de guardarse (una fecha pasa a ser "
                "99-99-9999; un importe, 9.999,99). Si has iniciado sesión, el "
                "fichero que falló también se guarda, cifrado, durante 15 días "
                "para arreglar el importador con él, y después se borra; no "
                "entra en las copias de seguridad y se borra al eliminar tu "
                "cuenta. Un fichero que se importa bien solo se guarda igual "
                "si tú lo envías con un aviso de error desde el asistente; si "
                "no, no se guarda nunca.",
            ]),
            ("Conexión bancaria (opcional)", [
                "Puedes conectar una cuenta bancaria para que la app concilie "
                "el dinero que entró y salió con lo que declaró tu bróker. "
                "Está desactivada salvo que la actives, alcanza solo a las "
                "cuentas que autorices y, mientras la conexión funciona en "
                "modo restringido, se ofrece a una lista corta de cuentas. Si "
                "nunca conectas un banco, nada de esta sección te afecta.",
                "La conexión se hace a través de Enable Banking Oy, un "
                "proveedor finlandés de servicios de información sobre "
                "cuentas autorizado bajo la PSD2, que mantiene el enlace "
                "regulado con tu banco. Te autenticas en las páginas de tu "
                "propio banco: esta app nunca ve tus credenciales bancarias. "
                "El acceso es de solo lectura sobre información de cuenta: no "
                "puede iniciarse ningún pago ni moverse dinero.",
                "Qué se guarda: el nombre del banco, un identificador opaco "
                "de sesión, la fecha en que caduca el consentimiento y, por "
                "cada cuenta que autorices, su nombre, divisa y número "
                "enmascarado (ES12 ···· 3456; el IBAN completo no se escribe "
                "nunca en disco) junto con los saldos leídos por última vez y "
                "cuándo se leyeron. Todo ello vive en tu carpeta privada de "
                "datos con el resto de tu información, y ningún otro usuario "
                "puede verlo.",
                "Un consentimiento dura como mucho 180 días, y normalmente "
                "menos, según tu banco. Puedes retirarlo cuando quieras desde "
                "la página Banco (Desconectar, que además cierra la sesión en "
                "Enable Banking) o desde la app de tu propio banco. Borrar tu "
                "cuenta elimina la conexión junto con todo lo demás.",
            ]),
            ("Apps de IA que conectas (opcional)", [
                "Puedes conectar una app de IA tuya, como Claude o ChatGPT, "
                "para que responda sobre tu cartera (Ajustes → MCP). Por esta "
                "vía no se comparte nada hasta que conectas una app y pulsas "
                "Permitir. Si nunca lo haces, nada de esta sección te afecta.",
                "Qué puede leer la app: tus posiciones, transacciones y "
                "watchlist; rentabilidad, dividendos, comisiones, riesgo y tu "
                "informe fiscal; tu perfil inversor, tu plan, tus reglas y tu "
                "diario de decisiones; lo que pediste recordar al asistente; "
                "tus alertas, ajustes e historial de notificaciones; y datos "
                "de mercado. MyBrainStock no le envía tu nombre, tu correo, "
                "tu fecha de nacimiento ni tu acceso de Google, pero sí las "
                "notas que hayas escrito tú, con lo que digan.",
                "Solo puede leer, salvo que marques también la casilla que le "
                "deja hacer cambios. Con ese permiso puede editar tus "
                "transacciones, watchlist, alertas, reglas, memoria y "
                "ajustes. Nunca puede borrar tu cuenta.",
                "Lo que la app pide llega a la empresa que la gestiona, que "
                "lo trata según su propia política de privacidad y los "
                "ajustes que tengas allí. Eso puede incluir conservarlo o "
                "usarlo para entrenar modelos: compruébalo antes de conectar. "
                "No controlamos a esa empresa, y desconectar la app no borra "
                "lo que ya recibió.",
                "Qué guardamos: el nombre de la app, la dirección a la que "
                "vuelve, los permisos que diste, las fechas y el correo de tu "
                "cuenta. Las claves de acceso se guardan solo como hash. Los "
                "registros del servidor anotan qué función se usó y si "
                "funcionó, nunca tu conversación con la app.",
                "Una conexión termina tras 30 días sin uso y, como mucho, a "
                "los 180 días. Puedes revocarla cuando quieras en Ajustes → "
                "MCP, y la app pierde el acceso al momento. Cerrar sesión no "
                "la desconecta; eliminar tu cuenta, sí.",
            ]),
            ("Cookies", [
                "Una cookie propia (ts_guest) recuerda que elegiste ver la app "
                "con datos de prueba, para no devolverte a la página de "
                "presentación. Cerrar sesión la borra. "
                "Iniciar sesión crea las cookies de sesión que "
                "el login necesita. No hay cookies publicitarias ni de "
                "seguimiento entre sitios, ni analítica de terceros.",
            ]),
            ("Terceros", [
                "Los datos de mercado se obtienen de proveedores públicos; "
                "esas peticiones llevan símbolos de cotización, nunca tu "
                "identidad.",
                "Si usas el asistente de IA, el texto de tus mensajes (más el "
                "contexto de cartera necesario para responder) se envía al "
                "proveedor de modelo configurado para esa respuesta. Si "
                "aportas tu propia clave de API, se guarda cifrada.",
                "Para encontrar los errores del asistente, sus respuestas se "
                "revisan automáticamente: si sus cifras aparecen en lo que el "
                "asistente recibió y si tu siguiente mensaje dice que una "
                "respuesta estaba mal. Algunas respuestas del asistente "
                "integrado (nunca las escritas con tu propia clave de API) "
                "las puntúa además del 1 al 5 un modelo de los mismos "
                "proveedores que las responden. Cuando el asistente no puede "
                "responder porque a la app le falta una función o la ayuda "
                "sobre ella, anota en pocas palabras qué faltaba (nunca tus "
                "palabras ni tus cifras), para saber qué construir. Solo se "
                "registran los recuentos, las notas y esa anotación, con una "
                "referencia a la respuesta, "
                "nunca su texto. Cuando apuntan a un error, podemos leer esa "
                "pregunta y esa respuesta en tus conversaciones guardadas "
                "(30 días) para corregir el asistente.",
                "Cuando valoras una respuesta con 👍 o 👎, esa pregunta, la "
                "respuesta y los últimos mensajes anteriores se guardan con el "
                "voto para corregir el asistente, y se borran a los 30 días.",
                "Si activas las notificaciones, se guarda la suscripción push de "
                "cada dispositivo (su dirección push del navegador y sus "
                "claves) para poder enviarte las notificaciones que actives; "
                "al desactivarlas se elimina.",
                "Si conectas un banco, la petición va a Enable Banking Oy, "
                "el proveedor autorizado de información sobre cuentas "
                "citado arriba; tus datos bancarios no se comparten con nadie más.",
                "Tus datos nunca se venden ni se usan para publicidad.",
            ]),
            ("Tus derechos y la eliminación", [
                "Puedes descargar todo lo que guarda la cuenta — libro, lista, "
                "ajustes, conversaciones, memorias y diario de decisiones — "
                "en un zip desde Ajustes → Preferencias → Datos y cuenta → "
                "Descargar tus datos.",
                "Puedes borrar tu cuenta con todos los datos "
                "desde Ajustes → Preferencias → Eliminar cuenta. El borrado "
                "elimina tu carpeta de datos y sus copias en la nube; los "
                "registros y las instantáneas de respaldo caducan por sí "
                "solos (unos 30 días).",
            ]),
        ],
    ),
    "it": (
        "Informativa sulla privacy",
        [
            ("Di cosa si tratta", [
                "MyBrainStock è un tracker di portafoglio a codice sorgente "
                "disponibile e senza scopo commerciale, gestito da una persona "
                "fisica. Questa pagina spiega quali dati l'app ospitata "
                "conserva e perché. Domande e richieste: scrivi a "
                f"{_CONTACT}.",
            ]),
            ("Dati che conserviamo", [
                "Identità dell'account: quando accedi con Google riceviamo il "
                "tuo indirizzo email, il nome visualizzato e la foto del "
                "profilo. L'email identifica la tua cartella di dati; dal tuo "
                "account Google non viene letto nient'altro. Se li indichi "
                "nelle domande iniziali, conserviamo anche il nome con cui vuoi "
                "essere chiamato e la tua data di nascita.",
                "I tuoi dati: la watchlist, le transazioni importate, le "
                "preferenze e le conversazioni con l'assistente che crei "
                "nell'app. Sono conservati in un bucket di archiviazione "
                "privato e non sono mai visibili ad altri utenti.",
                "Log del server: visualizzazioni di pagina ed errori, "
                "contrassegnati con uno slug di account pseudonimo e "
                "conservati per circa 30 giorni a fini di debug. Vi rientrano "
                "gli errori che il tuo browser incontra nell'app: l'errore, "
                "la schermata e il punto del nostro codice in cui si è "
                "verificato, con email e numeri oscurati. Copie di "
                "backup periodiche del bucket di archiviazione sono "
                "conservate per circa 30 giorni.",
                "Diagnostica delle importazioni: quando l'importazione di un "
                "estratto conto del broker non riesce, registriamo la sua "
                "struttura (intestazioni delle colonne, tipo di file, "
                "codifica e motivi per cui le righe sono state scartate) per "
                "poter correggere l'importatore. I valori vengono oscurati "
                "prima di essere salvati (una data diventa 99-99-9999, un "
                "importo 9.999,99). Se hai effettuato l'accesso, anche il file "
                "non importato viene conservato, cifrato, per 15 giorni per "
                "correggere l'importatore, poi viene eliminato; non finisce "
                "nei backup e si elimina con il tuo account. Un file importato "
                "senza errori viene conservato allo stesso modo solo se lo "
                "invii con una segnalazione dall'assistente; altrimenti non "
                "viene mai conservato.",
            ]),
            ("Collegamento bancario (facoltativo)", [
                "Puoi collegare un conto bancario affinché l'app possa "
                "riconciliare il denaro entrato e uscito con quanto "
                "comunicato dal tuo broker. La funzione è disattivata finché "
                "non la attivi, riguarda solo i conti che autorizzi e, "
                "finché il collegamento funziona in modalità limitata, è "
                "offerta a un piccolo elenco di conti autorizzati. Se non "
                "colleghi mai una banca, nulla di questa sezione ti "
                "riguarda.",
                "Il collegamento avviene tramite Enable Banking Oy, un "
                "prestatore finlandese di servizi di informazione sui conti "
                "autorizzato ai sensi della PSD2, che detiene il collegamento "
                "regolamentato con la tua banca. L'autenticazione avviene "
                "sulle pagine della tua banca: questa app non vede mai le "
                "tue credenziali bancarie. L'accesso è di sola lettura delle "
                "informazioni sui conti: non è possibile disporre alcun "
                "pagamento né spostare denaro.",
                "Cosa viene conservato: il nome della banca, un identificativo "
                "di sessione opaco, la data di scadenza del consenso e, per "
                "ogni conto che autorizzi, il nome, la valuta e il numero "
                "oscurato (ES12 ···· 3456: l'IBAN completo non viene mai "
                "scritto su disco), insieme agli ultimi saldi letti e al "
                "momento della lettura. Tutto ciò si trova nella tua cartella "
                "di dati privata insieme al resto dei tuoi dati e nessun "
                "altro utente può vederlo.",
                "Un consenso dura fino a 180 giorni e di solito meno, a "
                "seconda della tua banca. Puoi revocarlo in qualsiasi momento "
                "dalla pagina Banca (Disconnetti, che chiude anche la "
                "sessione presso Enable Banking) o dall'app della tua banca. "
                "Eliminando il tuo account si elimina anche il collegamento, "
                "insieme a tutto il resto.",
            ]),
            ("App di IA che colleghi (facoltativo)", [
                "Puoi collegare una tua app di IA, come Claude o ChatGPT, "
                "perché risponda sul tuo portafoglio (Impostazioni → MCP). "
                "Per questa via non viene condiviso nulla finché non colleghi "
                "un'app e premi Consenti. Se non lo fai mai, nulla di questa "
                "sezione ti riguarda.",
                "Cosa può leggere l'app: le tue posizioni, transazioni e "
                "watchlist; rendimento, dividendi, commissioni, rischio e il "
                "tuo report fiscale; il tuo profilo di investitore, il piano, "
                "le regole e il diario delle decisioni; ciò che hai chiesto "
                "all'assistente di ricordare; avvisi, impostazioni e "
                "cronologia delle notifiche; e dati di mercato. MyBrainStock "
                "non le invia il tuo nome, la tua email, la tua data di "
                "nascita né il tuo accesso Google, ma le invia le note che "
                "hai scritto tu, con quello che dicono.",
                "Può solo leggere, a meno che tu non spunti anche la casella "
                "che le permette di fare modifiche. Con quel permesso può "
                "modificare transazioni, watchlist, avvisi, regole, memoria e "
                "impostazioni. Non può mai eliminare il tuo account.",
                "Ciò che l'app richiede arriva all'azienda che la gestisce, "
                "che lo tratta secondo la propria informativa sulla privacy e "
                "le impostazioni che hai lì. Questo può includere conservarlo "
                "o usarlo per addestrare modelli: verificalo prima di "
                "collegarla. Non controlliamo quell'azienda, e scollegare "
                "l'app non cancella ciò che ha già ricevuto.",
                "Cosa conserviamo: il nome dell'app, l'indirizzo a cui "
                "ritorna, i permessi che hai dato, le date e l'email del tuo "
                "account. Le chiavi di accesso sono conservate solo come "
                "hash. I log del server annotano quale funzione è stata usata "
                "e se ha funzionato, mai la tua conversazione con l'app.",
                "Un collegamento termina dopo 30 giorni senza uso e al "
                "massimo dopo 180 giorni. Puoi revocarlo in qualsiasi momento "
                "in Impostazioni → MCP, e l'app perde subito l'accesso. "
                "Uscire non la scollega; eliminare l'account sì.",
            ]),
            ("Cookie", [
                "Un solo cookie di prima parte (ts_guest) ricorda che hai "
                "scelto di guardare l'app con dati di prova, così da non "
                "riportarti alla pagina di presentazione. Uscire lo cancella. "
                "L'accesso imposta i cookie di sessione necessari al login. "
                "Non ci sono cookie pubblicitari né di tracciamento "
                "cross-site e nessuno strumento di analisi di terze parti.",
            ]),
            ("Terze parti", [
                "I dati di mercato sono recuperati da fornitori pubblici di "
                "dati di mercato; queste richieste contengono i simboli dei "
                "titoli, mai la tua identità.",
                "Se usi l'assistente di IA, il testo dei tuoi messaggi (più "
                "il contesto del portafoglio necessario per rispondere) viene "
                "inviato al fornitore del modello configurato per quella "
                "risposta. Se usi una tua chiave API, questa viene conservata "
                "cifrata.",
                "Per trovare gli errori dell'assistente, le sue risposte "
                "vengono controllate automaticamente: se le cifre compaiono in "
                "ciò che l'assistente ha ricevuto e se il tuo messaggio "
                "successivo dice che una risposta era sbagliata. Alcune "
                "risposte dell'assistente integrato (mai quelle scritte con la "
                "tua chiave API) ricevono inoltre un voto da 1 a 5 da un "
                "modello degli stessi fornitori che le scrivono. Quando "
                "l'assistente non può rispondere perché all'app manca una "
                "funzione o la guida su di essa, annota in poche parole cosa "
                "mancava (mai le tue parole né le tue cifre), per sapere cosa "
                "costruire. Si registrano solo i conteggi, i voti e quella "
                "nota, con un riferimento alla "
                "risposta, mai il testo. Quando indicano un errore, possiamo "
                "leggere quella domanda e quella risposta nelle tue "
                "conversazioni salvate (30 giorni) per correggere "
                "l'assistente.",
                "Quando valuti una risposta con 👍 o 👎, quella domanda, la "
                "risposta e gli ultimi messaggi precedenti vengono conservati "
                "con il voto per correggere l'assistente, e cancellati dopo "
                "30 giorni.",
                "Se attivi le notifiche, la sottoscrizione push di ciascun "
                "dispositivo (il suo indirizzo push del browser e le chiavi) "
                "viene conservata affinché le notifiche che hai abilitato "
                "possano esservi inviate; disattivandole la sottoscrizione "
                "viene rimossa.",
                "Se colleghi una banca, la richiesta va a Enable Banking Oy, "
                "il prestatore di servizi di informazione sui conti "
                "autorizzato indicato sopra; i tuoi dati bancari non sono mai "
                "condivisi con nessun altro.",
                "I tuoi dati non vengono mai venduti né usati per scopi "
                "pubblicitari.",
            ]),
            ("I tuoi diritti e la cancellazione", [
                "Puoi scaricare tutto ciò che l'account contiene (registro "
                "delle operazioni, watchlist, impostazioni, conversazioni, "
                "memorie e diario delle decisioni) in un unico file zip da "
                "Impostazioni → Preferenze → Dati e account → Scarica i tuoi dati.",
                "Puoi eliminare da solo il tuo account e tutti i dati "
                "conservati da Impostazioni → Preferenze → Elimina account. "
                "L'eliminazione rimuove la tua cartella di dati e le sue "
                "copie nel cloud; le righe di log e gli snapshot di backup "
                "scadono secondo i propri tempi (circa 30 giorni).",
            ]),
        ],
    ),
}

_TERMS = {
    "en": (
        "Terms of use",
        [
            ("Not investment advice", [
                "MyBrainStock is an informational tool. Nothing in the app — "
                "prices, indicators, screeners, analyses or AI assistant "
                "replies — is investment advice, tax advice or a "
                "recommendation to buy or sell any security. Investment "
                "decisions and their consequences are yours alone.",
            ]),
            ("Data accuracy", [
                "Market data comes from third-party sources and may be "
                "delayed, incomplete or wrong. Past performance does not "
                "predict future results. Verify anything that matters against "
                "your broker or an official source before acting on it.",
            ]),
            ("The service", [
                "The app's source is public under the PolyForm Noncommercial "
                "License 1.0.0, and the app is provided free, as-is and "
                "as-available, without warranty of any kind. To the "
                "extent permitted by law, the operator is not liable for any "
                "loss arising from use of the app, including investment "
                "losses and data loss. The service may change or stop at any "
                "time.",
            ]),
            ("Your account", [
                "Use the app lawfully and don't abuse it (no scraping the "
                "authenticated app, probing other accounts, or overloading "
                "the service). Accounts that abuse the service can be "
                "removed. You can delete your account and data at any time "
                "from the Settings page.",
            ]),
            ("Changes", [
                "These terms may be updated; the date below reflects the "
                "latest revision. Continued use after a change means you "
                "accept the updated terms.",
            ]),
        ],
    ),
    "es": (
        "Condiciones de uso",
        [
            ("No es asesoramiento de inversión", [
                "MyBrainStock es una herramienta informativa. Nada en la app — "
                "precios, indicadores, cribadores, análisis o respuestas del "
                "asistente de IA — constituye asesoramiento de inversión ni "
                "fiscal, ni una recomendación de compra o venta de ningún "
                "valor. Las decisiones de inversión y sus consecuencias son "
                "únicamente tuyas.",
            ]),
            ("Exactitud de los datos", [
                "Los datos de mercado provienen de terceros y pueden llegar "
                "con retraso, incompletos o con errores. Las rentabilidades "
                "pasadas no predicen resultados futuros. Verifica cualquier "
                "dato importante con tu bróker o una fuente oficial antes de "
                "actuar.",
            ]),
            ("El servicio", [
                "El código de la app es público bajo la licencia PolyForm "
                "Noncommercial 1.0.0, y la app se ofrece gratis, tal cual y "
                "según disponibilidad, sin garantía de "
                "ningún tipo. En la medida en que la ley lo permita, el "
                "operador no responde de pérdidas derivadas del uso de la "
                "app, incluidas pérdidas de inversión y de datos. El servicio "
                "puede cambiar o cesar en cualquier momento.",
            ]),
            ("Tu cuenta", [
                "Usa la app de forma legal y sin abusos (nada de extraer "
                "datos de la app autenticada, sondear otras cuentas o "
                "sobrecargar el servicio). Las cuentas que abusen del "
                "servicio pueden ser eliminadas. Puedes borrar tu cuenta y "
                "tus datos en cualquier momento desde la página de Ajustes.",
            ]),
            ("Cambios", [
                "Estas condiciones pueden actualizarse; la fecha de abajo "
                "refleja la última revisión. Seguir usando la app tras un "
                "cambio implica aceptar las condiciones actualizadas.",
            ]),
        ],
    ),
    "it": (
        "Condizioni d'uso",
        [
            ("Non è consulenza in materia di investimenti", [
                "MyBrainStock è uno strumento informativo. Nulla nell'app "
                "(prezzi, indicatori, screener, analisi o risposte "
                "dell'assistente di IA) costituisce consulenza in materia di "
                "investimenti o fiscale, né una raccomandazione di acquisto o "
                "vendita di alcuno strumento finanziario. Le decisioni di "
                "investimento e le loro conseguenze sono esclusivamente "
                "tue.",
            ]),
            ("Accuratezza dei dati", [
                "I dati di mercato provengono da fonti di terzi e possono "
                "essere in ritardo, incompleti o errati. I rendimenti passati "
                "non sono indicativi di quelli futuri. Verifica ogni dato "
                "rilevante con il tuo broker o con una fonte ufficiale prima "
                "di agire.",
            ]),
            ("Il servizio", [
                "Il codice sorgente dell'app è pubblico con licenza PolyForm "
                "Noncommercial License 1.0.0 e l'app è fornita gratuitamente, "
                "\"così com'è\" e \"come disponibile\", senza garanzie di "
                "alcun tipo. Nella misura consentita dalla legge, il gestore "
                "non risponde di alcuna perdita derivante dall'uso dell'app, "
                "comprese le perdite di investimento e la perdita di dati. Il "
                "servizio può cambiare o cessare in qualsiasi momento.",
            ]),
            ("Il tuo account", [
                "Usa l'app in modo lecito e senza abusi (niente scraping "
                "dell'app autenticata, tentativi di accesso ad altri account "
                "o sovraccarico del servizio). Gli account che abusano del "
                "servizio possono essere rimossi. Puoi eliminare il tuo "
                "account e i tuoi dati in qualsiasi momento dalla pagina "
                "Impostazioni.",
            ]),
            ("Modifiche", [
                "Queste condizioni possono essere aggiornate; la data "
                "riportata di seguito indica l'ultima revisione. Continuare "
                "a usare l'app dopo una modifica comporta l'accettazione "
                "delle condizioni aggiornate.",
            ]),
        ],
    ),
}

_UI = {
    "en": {"updated": "Last updated", "home": "Back to MyBrainStock",
           "privacy": "Privacy policy", "terms": "Terms of use"},
    "es": {"updated": "Última actualización", "home": "Volver a MyBrainStock",
           "privacy": "Política de privacidad", "terms": "Condiciones de uso"},
    "it": {"updated": "Ultimo aggiornamento", "home": "Torna a MyBrainStock",
           "privacy": "Informativa sulla privacy", "terms": "Condizioni d'uso"},
}

# Matches the landing's dark surface (seo.THEME_COLOR family) without pulling
# in its whole stylesheet: legal pages should cost one small response.
_CSS = Template("""
:root { color-scheme: dark; }
body { margin: 0; background: $page; color: $text;
       font: 16px/1.65 system-ui, -apple-system, "Segoe UI", sans-serif; }
main { max-width: 44rem; margin: 0 auto; padding: 3rem 1.25rem 4rem; }
h1 { font-size: 1.7rem; line-height: 1.25; margin: 0 0 0.4rem; }
h2 { font-size: 1.1rem; margin: 2rem 0 0.5rem; }
p { margin: 0.6rem 0; color: $secondary; }
a { color: $accent; }
nav { display: flex; gap: 1rem; flex-wrap: wrap; margin-top: 2.5rem;
      padding-top: 1rem; border-top: 1px solid $border; font-size: 0.9rem; }
.updated { color: $muted; font-size: 0.85rem; margin-bottom: 1.5rem; }
a:focus-visible { outline: 2px solid $accent; outline-offset: 2px; }
@media (pointer: coarse) {
  nav a { display: inline-flex; align-items: center; min-height: 44px; }
}
""").substitute(
    page=ds.SURFACE_PAGE,
    text=ds.TEXT_PRIMARY,
    secondary=ds.TEXT_SECONDARY,
    accent=ds.BRAND_ACCENT,
    border=ds.BORDER,
    muted=ds.TEXT_MUTED,
)


POLICY = csp.policy(styles=[csp.source(_CSS)])


def _linkify(text: str) -> str:
    """Escape a paragraph, then re-link the one address the copy may contain."""
    out = esc(text)
    if _CONTACT in text:
        addr = esc(_CONTACT)
        out = out.replace(addr, f'<a href="mailto:{addr}">{addr}</a>')
    return out


def document(doc: str, lang: str) -> str:
    """The full HTML document for `doc` ("privacy" | "terms") in `lang`."""
    lang = lang if lang in LANGUAGES else DEFAULT_LANG
    title, sections = (_PRIVACY if doc == "privacy" else _TERMS)[lang]
    ui = _UI[lang]

    body = "".join(
        f"<h2>{esc(heading)}</h2>"
        + "".join(f"<p>{_linkify(p)}</p>" for p in paragraphs)
        for heading, paragraphs in sections
    )
    other = PATH_TERMS if doc == "privacy" else PATH_PRIVACY
    other_label = ui["terms"] if doc == "privacy" else ui["privacy"]
    lang_q = f"?lang={lang}" if lang != DEFAULT_LANG else ""

    return (
        "<!doctype html>"
        f'<html lang="{lang}"><head>'
        '<meta charset="utf-8">'
        '<meta name="viewport" '
        'content="width=device-width, initial-scale=1, viewport-fit=cover">'
        f'<meta name="theme-color" content="{ds.SURFACE_PAGE}">'
        '<meta name="robots" content="noindex">'
        f"<title>{esc(title)} — MyBrainStock</title>"
        f"<style>{_CSS}</style>"
        "</head><body><main>"
        f"<h1>{esc(title)}</h1>"
        f'<p class="updated">{esc(ui["updated"])}: {LAST_UPDATED}</p>'
        f"{body}"
        "<nav>"
        f'<a href="/">{esc(ui["home"])}</a>'
        f'<a href="{other}{lang_q}">{esc(other_label)}</a>'
        "</nav>"
        "</main></body></html>"
    )
