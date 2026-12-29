"""Distractors for the plan evaluator (D-177): plausible tools from outside the desktop,
mail to shopping, each with the slots and phrases a real one would have. They exist
to measure the planner against the number of tools it is offered, so they are fixed
and in a fixed order: `distractors(n)` gives the first `n`, the categories taken in
turn, and the same `n` is the same tools on every run."""

from collections.abc import Mapping, Sequence
from itertools import chain, zip_longest

from orfeo.domain.intent import Intent, Risk
from orfeo.domain.language import Language
from orfeo.domain.plan_eval import fake_tool
from orfeo.domain.slots import ChoiceSlot, IntSlot, SlotSpec, TextSlot

G, Y, R = Risk.GREEN, Risk.YELLOW, Risk.RED


def _text(name: str) -> TextSlot:
    return TextSlot(name=name)


def _int(name: str, low: int, high: int) -> IntSlot:
    return IntSlot(name=name, minimum=low, maximum=high)


def _pick(name: str, said: Mapping[str, tuple[str, str]]) -> ChoiceSlot:
    """A choice whose values are said one way in Spanish and another in English."""
    return ChoiceSlot(
        name=name,
        phrases={
            Language.ES: {es: value for value, (es, _) in said.items()},
            Language.EN: {en: value for value, (_, en) in said.items()},
        },
    )


def _tool(intent_id: str, risk: Risk, slots: Sequence[SlotSpec], es: str, en: str) -> Intent:
    return fake_tool(
        intent_id,
        risk,
        {spec.name: spec for spec in slots},
        {Language.ES: (es,), Language.EN: (en,)},
        asked_by=(
            {Language.ES: es.split()[:1], Language.EN: en.split()[:1]} if risk is R else None
        ),
    )


_ROOM = {
    "living": ("salón", "living room"),
    "kitchen": ("cocina", "kitchen"),
    "bedroom": ("dormitorio", "bedroom"),
    "office": ("oficina", "office"),
}
_SWITCH = {"on": ("activa", "on"), "off": ("desactiva", "off")}
_DAY = {"today": ("hoy", "today"), "tomorrow": ("mañana", "tomorrow")}
_WEEKDAY = {
    "mon": ("lunes", "monday"),
    "tue": ("martes", "tuesday"),
    "wed": ("miércoles", "wednesday"),
    "thu": ("jueves", "thursday"),
    "fri": ("viernes", "friday"),
}

_MAIL = (
    _tool(
        "mail_send",
        Y,
        (_text("to"), _text("subject")),
        "manda un correo a Laura sobre la reunión",
        "send an email to Laura about the meeting",
    ),
    _tool(
        "mail_reply",
        Y,
        (_text("body"),),
        "responde al último correo diciendo que llego tarde",
        "reply to the last email saying I'll be late",
    ),
    _tool(
        "mail_forward",
        Y,
        (_text("to"),),
        "reenvía este correo a Marcos",
        "forward this email to Marcos",
    ),
    _tool("mail_archive", G, (), "archiva este correo", "archive this email"),
    _tool("mail_delete", Y, (), "borra este correo", "delete this email"),
    _tool("mail_mark_read", G, (), "marca el correo como leído", "mark this email as read"),
    _tool("mail_mark_unread", G, (), "márcalo como no leído", "mark it as unread"),
    _tool("mail_flag", G, (), "marca este correo como importante", "flag this email"),
    _tool(
        "mail_search",
        G,
        (_text("query"),),
        "busca en el correo las facturas de la luz",
        "search my mail for the power bills",
    ),
    _tool(
        "mail_unread_count",
        G,
        (),
        "¿cuántos correos sin leer tengo?",
        "how many unread emails do I have",
    ),
    _tool("mail_read_latest", G, (), "léeme el último correo", "read me the latest email"),
    _tool("mail_open_inbox", G, (), "abre la bandeja de entrada", "open my inbox"),
    _tool(
        "mail_draft",
        G,
        (_text("subject"),),
        "crea un borrador con asunto presupuesto",
        "start a draft titled budget",
    ),
    _tool(
        "mail_label",
        G,
        (_text("label"),),
        "etiqueta este correo como facturas",
        "label this email as invoices",
    ),
    _tool(
        "mail_snooze",
        G,
        (_int("hours", 1, 72),),
        "pospón este correo 3 horas",
        "snooze this email for 3 hours",
    ),
    _tool(
        "mail_unsubscribe",
        Y,
        (),
        "date de baja de este boletín",
        "unsubscribe from this newsletter",
    ),
    _tool("mail_block_sender", Y, (), "bloquea a este remitente", "block this sender"),
    _tool(
        "mail_move",
        G,
        (_text("folder"),),
        "mueve este correo a la carpeta proyectos",
        "move this email to the projects folder",
    ),
    _tool(
        "mail_attach_file",
        G,
        (_text("file"),),
        "adjunta el informe trimestral",
        "attach the quarterly report",
    ),
    _tool("mail_sync", G, (), "sincroniza el correo", "sync my mail"),
)

_CALENDAR = (
    _tool(
        "calendar_add_event",
        Y,
        (_text("title"), _int("hour", 0, 23)),
        "pon en el calendario dentista a las 10",
        "add dentist at 10 to my calendar",
    ),
    _tool(
        "calendar_today", G, (), "¿qué tengo hoy en el calendario?", "what's on my calendar today"
    ),
    _tool("calendar_tomorrow", G, (), "¿qué tengo mañana?", "what do I have tomorrow"),
    _tool("calendar_week", G, (), "¿qué tengo esta semana?", "what does my week look like"),
    _tool("calendar_next_event", G, (), "¿cuál es mi próxima reunión?", "what's my next meeting"),
    _tool(
        "calendar_cancel_event",
        Y,
        (_text("title"),),
        "cancela la reunión de presupuesto",
        "cancel the budget meeting",
    ),
    _tool(
        "calendar_move_event",
        Y,
        (_text("title"), _int("hour", 0, 23)),
        "mueve la reunión de equipo a las 4",
        "move the team meeting to 4",
    ),
    _tool(
        "calendar_invite",
        Y,
        (_text("who"),),
        "invita a Sofía a la próxima reunión",
        "invite Sofia to the next meeting",
    ),
    _tool("calendar_accept", G, (), "acepta la invitación", "accept the invite"),
    _tool("calendar_decline", G, (), "rechaza la invitación", "decline the invite"),
    _tool(
        "calendar_free_slots",
        G,
        (_pick("day", _DAY),),
        "¿cuándo estoy libre mañana?",
        "when am I free tomorrow",
    ),
    _tool(
        "calendar_block_focus",
        G,
        (_int("hours", 1, 8),),
        "bloquea 2 horas para concentrarme",
        "block 2 hours of focus time",
    ),
    _tool(
        "calendar_event_alert",
        G,
        (_int("minutes", 5, 120),),
        "pon una alerta 15 minutos antes de la reunión",
        "set an alert 15 minutes before the meeting",
    ),
    _tool(
        "calendar_birthdays",
        G,
        (),
        "¿qué cumpleaños hay este mes?",
        "whose birthday is it this month",
    ),
    _tool("calendar_holiday", G, (), "¿cuándo es el próximo festivo?", "when's the next holiday"),
    _tool(
        "calendar_join_call",
        G,
        (),
        "únete a la videollamada de la reunión",
        "join the meeting's video call",
    ),
    _tool(
        "calendar_out_of_office",
        Y,
        (_int("days", 1, 30),),
        "ponme fuera de la oficina 5 días",
        "set me out of office for 5 days",
    ),
    _tool(
        "calendar_share",
        Y,
        (_text("who"),),
        "comparte mi calendario con Andrés",
        "share my calendar with Andres",
    ),
    _tool("calendar_open", G, (), "abre el calendario", "open my calendar"),
    _tool(
        "calendar_recurring",
        Y,
        (_text("title"), _pick("weekday", _WEEKDAY)),
        "repite la reunión de equipo cada lunes",
        "make the team meeting repeat every monday",
    ),
)

_NOTES = (
    _tool(
        "notes_create",
        G,
        (_text("text"),),
        "crea una nota que diga comprar pilas",
        "make a note saying buy batteries",
    ),
    _tool(
        "notes_append",
        G,
        (_text("text"),),
        "añade a la nota de ideas probar el modo oscuro",
        "add try dark mode to my ideas note",
    ),
    _tool(
        "notes_search",
        G,
        (_text("query"),),
        "busca en mis notas la receta de lentejas",
        "search my notes for the lentil recipe",
    ),
    _tool("notes_read_last", G, (), "léeme la última nota", "read me my last note"),
    _tool(
        "notes_delete",
        Y,
        (_text("title"),),
        "borra la nota de la mudanza",
        "delete the moving note",
    ),
    _tool(
        "notes_pin", G, (_text("title"),), "fija la nota de contraseñas wifi", "pin the wifi note"
    ),
    _tool("notes_list", G, (), "¿qué notas tengo?", "list my notes"),
    _tool(
        "notes_share",
        Y,
        (_text("who"),),
        "comparte esta nota con Elena",
        "share this note with Elena",
    ),
    _tool(
        "notes_checklist_add",
        G,
        (_text("item"),),
        "añade revisar el aceite a mi checklist",
        "add check the oil to my checklist",
    ),
    _tool(
        "notes_checklist_done",
        G,
        (_text("item"),),
        "marca revisar el aceite como hecho",
        "check off check the oil",
    ),
    _tool(
        "notes_todo_add",
        G,
        (_text("task"),),
        "apunta llamar al banco en mis tareas",
        "add call the bank to my to-dos",
    ),
    _tool("notes_todo_list", G, (), "¿qué tareas tengo pendientes?", "what's on my to-do list"),
    _tool(
        "notes_todo_complete",
        G,
        (_text("task"),),
        "completa la tarea llamar al banco",
        "complete the task call the bank",
    ),
    _tool(
        "notes_todo_priority",
        G,
        (_text("task"), _pick("level", {"high": ("alta", "high"), "low": ("baja", "low")})),
        "pon prioridad alta a llamar al banco",
        "set call the bank to high priority",
    ),
    _tool(
        "notes_journal",
        G,
        (_text("text"),),
        "escribe en el diario que hoy fue un buen día",
        "journal that today was a good day",
    ),
    _tool(
        "notes_tag", G, (_text("tag"),), "etiqueta esta nota como viajes", "tag this note travel"
    ),
    _tool(
        "notes_export_pdf",
        G,
        (_text("title"),),
        "exporta la nota de recetas a PDF",
        "export the recipes note as a PDF",
    ),
    _tool("notes_open", G, (_text("title"),), "abre la nota de recetas", "open my recipes note"),
    _tool(
        "notes_rename",
        G,
        (_text("title"),),
        "renombra esta nota a viaje a Lisboa",
        "rename this note to Lisbon trip",
    ),
    _tool(
        "notes_word_count",
        G,
        (),
        "¿cuántas palabras tiene esta nota?",
        "how many words are in this note",
    ),
)

_MUSIC = (
    _tool(
        "music_play_playlist",
        G,
        (_text("playlist"),),
        "pon la lista para correr",
        "play my running playlist",
    ),
    _tool("music_play_artist", G, (_text("artist"),), "pon algo de Rosalía", "play some Rosalia"),
    _tool(
        "music_play_album",
        G,
        (_text("album"),),
        "pon el disco El mal querer",
        "play the album Abbey Road",
    ),
    _tool("music_like_track", G, (), "me gusta esta canción", "like this song"),
    _tool(
        "music_add_to_playlist",
        G,
        (_text("playlist"),),
        "añade esta canción a la lista de favoritas",
        "add this song to my favorites playlist",
    ),
    _tool(
        "music_create_playlist",
        G,
        (_text("name"),),
        "crea una lista llamada verano",
        "create a playlist called summer",
    ),
    _tool("music_shuffle", G, (_pick("state", _SWITCH),), "activa el aleatorio", "turn shuffle on"),
    _tool(
        "music_repeat",
        G,
        (_pick("mode", {"one": ("una", "one"), "all": ("todas", "all"), "off": ("nada", "off")}),),
        "repite todas las canciones",
        "repeat all songs",
    ),
    _tool(
        "music_queue_song",
        G,
        (_text("song"),),
        "pon a la cola Bohemian Rhapsody",
        "queue Bohemian Rhapsody",
    ),
    _tool("music_lyrics", G, (), "muéstrame la letra", "show me the lyrics"),
    _tool(
        "music_radio",
        G,
        (_text("artist"),),
        "pon una radio basada en Shakira",
        "start a radio based on Shakira",
    ),
    _tool(
        "music_podcast_latest",
        G,
        (_text("show"),),
        "pon el último episodio de Nadie Sabe Nada",
        "play the latest episode of Radiolab",
    ),
    _tool(
        "music_podcast_subscribe",
        G,
        (_text("show"),),
        "suscríbete al podcast Radiolab",
        "subscribe to the Radiolab podcast",
    ),
    _tool(
        "music_sleep_timer",
        G,
        (_int("minutes", 5, 120),),
        "apaga la música en 30 minutos",
        "stop the music in 30 minutes",
    ),
    _tool(
        "music_equalizer",
        G,
        (_pick("preset", {"bass": ("graves", "bass"), "vocal": ("voz", "vocal")}),),
        "pon el ecualizador en graves",
        "set the equalizer to bass",
    ),
    _tool(
        "music_cast",
        Y,
        (_text("device"),),
        "envía la música al altavoz de la cocina",
        "cast the music to the kitchen speaker",
    ),
    _tool("music_discover", G, (), "pon mi descubrimiento semanal", "play my discover weekly"),
    _tool("music_artist_bio", G, (), "háblame de este artista", "tell me about this artist"),
    _tool(
        "music_download",
        G,
        (),
        "descarga este disco para escucharlo sin conexión",
        "download this album for offline listening",
    ),
    _tool(
        "music_crossfade",
        G,
        (_int("seconds", 0, 12),),
        "pon el fundido entre canciones en 5 segundos",
        "set crossfade to 5 seconds",
    ),
)

_FILES = (
    _tool("files_open", G, (_text("name"),), "abre el archivo presupuesto", "open the budget file"),
    _tool(
        "files_search",
        G,
        (_text("query"),),
        "busca los archivos del contrato",
        "find the contract files",
    ),
    _tool("files_recent", G, (), "¿qué archivos abrí hace poco?", "show my recent files"),
    _tool(
        "files_rename",
        Y,
        (_text("name"),),
        "renombra este archivo a factura marzo",
        "rename this file to march invoice",
    ),
    _tool(
        "files_move",
        Y,
        (_text("folder"),),
        "mueve este archivo a la carpeta impuestos",
        "move this file to the taxes folder",
    ),
    _tool(
        "files_copy",
        G,
        (_text("folder"),),
        "copia este archivo a la carpeta compartida",
        "copy this file to the shared folder",
    ),
    _tool(
        "files_delete", Y, (_text("name"),), "borra el archivo borrador", "delete the draft file"
    ),
    _tool("files_trash_empty", R, (), "vacía la papelera", "empty the trash"),
    _tool(
        "files_compress", G, (_text("name"),), "comprime la carpeta fotos", "zip the photos folder"
    ),
    _tool(
        "files_extract",
        G,
        (_text("name"),),
        "descomprime el archivo descargas",
        "unzip the downloads archive",
    ),
    _tool(
        "files_share_link",
        Y,
        (_text("name"),),
        "crea un enlace para compartir el informe",
        "make a share link for the report",
    ),
    _tool(
        "files_upload",
        Y,
        (_text("name"),),
        "sube el informe a la nube",
        "upload the report to the cloud",
    ),
    _tool("files_downloads", G, (), "abre la carpeta de descargas", "open my downloads folder"),
    _tool(
        "files_new_folder",
        G,
        (_text("name"),),
        "crea una carpeta llamada viajes",
        "create a folder called trips",
    ),
    _tool(
        "files_disk_usage",
        G,
        (),
        "¿cuánto espacio libre me queda?",
        "how much disk space is left",
    ),
    _tool(
        "files_convert_pdf",
        G,
        (_text("name"),),
        "convierte el documento carta a PDF",
        "convert the letter document to PDF",
    ),
    _tool(
        "files_backup", Y, (), "haz una copia de seguridad de documentos", "back up my documents"
    ),
    _tool(
        "files_sort_downloads",
        G,
        (),
        "ordena las descargas por fecha",
        "sort my downloads by date",
    ),
    _tool(
        "files_show_hidden",
        G,
        (_pick("state", _SWITCH),),
        "activa los archivos ocultos",
        "turn hidden files on",
    ),
    _tool("files_duplicates", G, (), "busca archivos duplicados", "find duplicate files"),
)

_HOME = (
    _tool(
        "home_lights_on",
        G,
        (_pick("room", _ROOM),),
        "enciende las luces de la cocina",
        "turn on the kitchen lights",
    ),
    _tool(
        "home_lights_off",
        G,
        (_pick("room", _ROOM),),
        "apaga las luces del dormitorio",
        "turn off the bedroom lights",
    ),
    _tool(
        "home_lights_dim",
        G,
        (_pick("room", _ROOM), _int("percent", 1, 100)),
        "baja las luces del salón al 30",
        "dim the living room lights to 30",
    ),
    _tool(
        "home_lights_color",
        G,
        (
            _pick("room", _ROOM),
            _pick("color", {"warm": ("cálida", "warm"), "cold": ("fría", "cold")}),
        ),
        "pon luz cálida en la oficina",
        "make the office light warm",
    ),
    _tool(
        "home_thermostat_set",
        G,
        (_int("degrees", 10, 30),),
        "pon la calefacción a 21 grados",
        "set the thermostat to 21",
    ),
    _tool(
        "home_thermostat_status",
        G,
        (),
        "¿a qué temperatura está la casa?",
        "what's the temperature at home",
    ),
    _tool("home_lock_door", Y, (), "cierra la puerta principal con llave", "lock the front door"),
    _tool("home_unlock_door", R, (), "abre la cerradura de la puerta", "unlock the front door"),
    _tool("home_garage_open", R, (), "abre el garaje", "open the garage"),
    _tool("home_garage_close", Y, (), "cierra el garaje", "close the garage"),
    _tool(
        "home_vacuum_start",
        G,
        (_pick("room", _ROOM),),
        "aspira la cocina",
        "vacuum the kitchen",
    ),
    _tool("home_vacuum_dock", G, (), "manda la aspiradora a su base", "send the vacuum home"),
    _tool(
        "home_blinds",
        G,
        (
            _pick("room", _ROOM),
            _pick("position", {"up": ("sube", "raise"), "down": ("baja", "lower")}),
        ),
        "sube las persianas del dormitorio",
        "raise the bedroom blinds",
    ),
    _tool(
        "home_plug",
        G,
        (_text("device"), _pick("state", {"on": ("enciende", "on"), "off": ("apaga", "off")})),
        "apaga el enchufe de la cafetera",
        "turn off the coffee maker plug",
    ),
    _tool(
        "home_camera_show",
        G,
        (_pick("camera", {"door": ("entrada", "front door"), "garden": ("jardín", "garden")}),),
        "muéstrame la cámara de la entrada",
        "show me the front door camera",
    ),
    _tool("home_alarm_arm", Y, (), "activa la alarma de casa", "arm the house alarm"),
    _tool("home_alarm_disarm", R, (), "desactiva la alarma de casa", "disarm the house alarm"),
    _tool(
        "home_mode",
        G,
        (_pick("mode", {"movie": ("cine", "movie"), "dinner": ("cena", "dinner")}),),
        "pon la casa en modo cine",
        "put the house in movie mode",
    ),
    _tool(
        "home_energy_today",
        G,
        (),
        "¿cuánta luz hemos gastado hoy?",
        "how much energy did we use today",
    ),
    _tool(
        "home_humidity",
        G,
        (_pick("room", _ROOM),),
        "¿qué humedad hay en el dormitorio?",
        "what's the humidity in the bedroom",
    ),
)

_DEV = (
    _tool("dev_git_status", G, (), "muestra el estado de git", "show the git status"),
    _tool(
        "dev_git_pull", G, (), "trae los últimos cambios del repositorio", "pull the latest changes"
    ),
    _tool(
        "dev_git_commit",
        Y,
        (_text("message"),),
        "haz commit con el mensaje arregla el login",
        "commit with the message fix the login",
    ),
    _tool("dev_git_push", R, (), "sube los commits al remoto", "push my commits"),
    _tool(
        "dev_branch_create",
        G,
        (_text("name"),),
        "crea la rama nueva-portada",
        "create the branch new-homepage",
    ),
    _tool(
        "dev_branch_switch",
        G,
        (_text("name"),),
        "cámbiate a la rama main",
        "switch to the main branch",
    ),
    _tool("dev_run_tests", G, (), "corre los tests", "run the tests"),
    _tool("dev_build", G, (), "compila el proyecto", "build the project"),
    _tool(
        "dev_deploy",
        R,
        (
            _pick(
                "env",
                {"staging": ("pruebas", "staging"), "production": ("producción", "production")},
            ),
        ),
        "despliega a pruebas",
        "deploy to staging",
    ),
    _tool("dev_ci_status", G, (), "¿pasó la integración continua?", "did CI pass"),
    _tool("dev_pr_list", G, (), "lista mis pull requests abiertas", "list my open pull requests"),
    _tool(
        "dev_pr_open",
        Y,
        (_text("title"),),
        "abre una pull request llamada arregla el login",
        "open a pull request called fix the login",
    ),
    _tool(
        "dev_issue_create",
        Y,
        (_text("title"),),
        "crea una incidencia: el login falla en móvil",
        "file an issue: login fails on mobile",
    ),
    _tool(
        "dev_issue_search",
        G,
        (_text("query"),),
        "busca incidencias sobre el login",
        "search issues about the login",
    ),
    _tool(
        "dev_logs_tail", G, (_text("service"),), "muestra los logs de nginx", "tail the nginx logs"
    ),
    _tool(
        "dev_container_restart",
        Y,
        (_text("name"),),
        "reinicia el contenedor postgres",
        "restart the postgres container",
    ),
    _tool(
        "dev_container_list", G, (), "¿qué contenedores están corriendo?", "list running containers"
    ),
    _tool(
        "dev_port_kill",
        R,
        (_int("port", 1, 65535),),
        "mata lo que esté en el puerto 3000",
        "kill whatever is on port 3000",
    ),
    _tool(
        "dev_docs_search",
        G,
        (_text("query"),),
        "busca en la documentación asyncio gather",
        "search the docs for asyncio gather",
    ),
    _tool("dev_format_code", G, (), "formatea el código", "format the code"),
)

_SHOPPING = (
    _tool(
        "shop_cart_add",
        G,
        (_text("item"), _int("quantity", 1, 20)),
        "añade 2 cartones de leche al carrito",
        "add 2 cartons of milk to the cart",
    ),
    _tool(
        "shop_cart_remove",
        G,
        (_text("item"),),
        "quita el cargador del carrito",
        "remove the charger from the cart",
    ),
    _tool("shop_cart_show", G, (), "¿qué hay en el carrito?", "what's in my cart"),
    _tool("shop_checkout", R, (), "paga el carrito", "check out my cart"),
    _tool(
        "shop_search",
        G,
        (_text("query"),),
        "busca auriculares inalámbricos en la tienda",
        "search the store for wireless headphones",
    ),
    _tool("shop_track_order", G, (), "¿dónde está mi pedido?", "where's my order"),
    _tool(
        "shop_reorder",
        Y,
        (_text("item"),),
        "vuelve a pedir el café de siempre",
        "reorder my usual coffee",
    ),
    _tool(
        "shop_price_alert",
        G,
        (_text("item"), _int("price", 1, 10000)),
        "avísame si la cámara baja de 300",
        "alert me if the camera drops below 300",
    ),
    _tool(
        "shop_wishlist_add",
        G,
        (_text("item"),),
        "añade la bici a mi lista de deseos",
        "add the bike to my wishlist",
    ),
    _tool("shop_wishlist_show", G, (), "muéstrame mi lista de deseos", "show my wishlist"),
    _tool(
        "shop_list_add",
        G,
        (_text("item"),),
        "añade huevos a la lista de la compra",
        "add eggs to the shopping list",
    ),
    _tool("shop_list_show", G, (), "¿qué hay en la lista de la compra?", "read the shopping list"),
    _tool("shop_list_clear", Y, (), "vacía la lista de la compra", "clear the shopping list"),
    _tool("shop_coupons", G, (), "¿hay cupones para el súper?", "any coupons for the supermarket"),
    _tool(
        "shop_return",
        Y,
        (_text("item"),),
        "devuelve los zapatos que pedí",
        "return the shoes I ordered",
    ),
    _tool(
        "shop_delivery_slot",
        G,
        (_pick("day", _DAY),),
        "reserva la entrega para mañana",
        "book delivery for tomorrow",
    ),
    _tool(
        "shop_compare",
        G,
        (_text("item"),),
        "compara precios de la freidora de aire",
        "compare prices for the air fryer",
    ),
    _tool("shop_order_history", G, (), "¿qué he pedido este mes?", "show my orders this month"),
    _tool(
        "shop_gift_card",
        G,
        (),
        "¿cuánto saldo tiene mi tarjeta regalo?",
        "what's my gift card balance",
    ),
    _tool(
        "shop_subscribe",
        Y,
        (_text("item"),),
        "suscríbete al pienso del perro cada mes",
        "subscribe to dog food every month",
    ),
)

DISTRACTORS: tuple[Intent, ...] = tuple(
    tool
    for tool in chain.from_iterable(
        zip_longest(_MAIL, _CALENDAR, _NOTES, _MUSIC, _FILES, _HOME, _DEV, _SHOPPING)
    )
    if tool is not None
)
"""Every distractor, the categories taken in turn: any first `n` spread across them."""


def distractors(count: int) -> tuple[Intent, ...]:
    """The first `count` distractors; raises `ValueError` past the fixed list."""
    if not 0 <= count <= len(DISTRACTORS):
        msg = f"distractors: from 0 to {len(DISTRACTORS)}, not {count}"
        raise ValueError(msg)
    return DISTRACTORS[:count]
