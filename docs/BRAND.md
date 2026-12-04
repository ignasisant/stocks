# MyBrainStock — voz y bio

## Tono de voz

- **Corto y directo.** Una idea por frase. Si cabe en 120 caracteres, no usa 200.
- **Cercano, sin jerga.** "Tu cartera", "te lo calculo", no "optimice su exposición".
- **Concreto.** Un número o un ejemplo antes que un adjetivo. Cifras con su moneda.
- **Educativo, nunca consejo.** Explicamos cómo se calcula o cómo se declara. No decimos "compra X". Nunca prometemos rentabilidad.
- **Honesto con los límites.** Si la IA no sabe algo, lo dice. Si un dato falta, se ve el hueco.
- **Fundador técnico, en primera persona.** "Lo construí porque…", sin plural mayestático.
- Sin emojis como adorno ni signos de exclamación en cadena. Español de España por defecto.

Aviso legal en bio, guías y vídeos: *Contenido educativo, no es asesoramiento financiero.*

## Bio única

> Tu cartera, leída por una IA. Impuestos españoles hechos.

Con aviso (cuando la red lo permita): *Educativo, no es asesoramiento financiero.*

## Enlace por red

Un `utm_source` distinto en cada una, para ver en `stocks logs funnel` qué red trae gente.

En la bio va la **dirección corta**: redirige a la home con el enlace completo
(`src/stocks/web/shortlinks.py`), así el perfil enseña `mybrainstock.com/ig` y
no una URL con parámetros. Una red nueva se añade a `shortlinks.SOURCES`.

| Red | Dirección corta (la de la bio) | Enlace completo |
|---|---|---|
| Instagram | mybrainstock.com/ig | https://mybrainstock.com/?utm_source=instagram&utm_medium=bio |
| TikTok | mybrainstock.com/tiktok | https://mybrainstock.com/?utm_source=tiktok&utm_medium=bio |
| X | mybrainstock.com/x | https://mybrainstock.com/?utm_source=x&utm_medium=bio |
| LinkedIn | mybrainstock.com/li | https://mybrainstock.com/?utm_source=linkedin&utm_medium=bio |
| YouTube | mybrainstock.com/yt | https://mybrainstock.com/?utm_source=youtube&utm_medium=bio |
| Threads | mybrainstock.com/threads | https://mybrainstock.com/?utm_source=threads&utm_medium=bio |
| Bluesky | mybrainstock.com/bsky | https://mybrainstock.com/?utm_source=bluesky&utm_medium=bio |
| Reddit | mybrainstock.com/reddit | https://mybrainstock.com/?utm_source=reddit&utm_medium=bio |

La landing enseña en el pie los perfiles que ya existen (`landing.SOCIALS`).
Se añade uno cuando su cuenta está creada, no antes.

## Marca visual

### Símbolo

El toro: escudo, velas y flecha que sube. Dos colores, siempre de los tokens del sistema de diseño.

| Variante | Archivo | Cuándo |
|---|---|---|
| Fondo oscuro | `src/stocks/web/assets/mybrainstock-icon.svg` | Por defecto: app, landing, guías, OG, vídeo |
| Fondo claro | `src/stocks/web/assets/mybrainstock-icon-light.svg` | Tema claro de la app, README, documentos |
| Logo (símbolo + nombre) | `docs/brand/logo-dark.png`, `logo-light.png` | Donde quepa el nombre: firmas, cabeceras, presentaciones |

- Espacio libre alrededor: un cuarto del lado del símbolo como mínimo.
- Tamaño mínimo: 24 px en pantalla. A 16 px (pestaña del navegador) el dibujo
  se empasta; es un límite conocido del toro, no un fallo del archivo.
- No: estirarlo, girarlo, cambiarle los colores, ponerle sombra o contorno, ni
  ponerlo sobre una foto sin una capa del color de fondo.

### Color

| Uso | Oscuro | Claro |
|---|---|---|
| Fondo | `#18161C` | `#F5F4F7` |
| Acento (símbolo, enlaces) | `#A98EF7` | `#6B3FD4` |
| Botón principal | `#7F3FE8` | `#7F3FE8` |
| Texto | `#F9F9FA` | `#1B1920` |
| Texto secundario | `#A09DAA` | — |

La fuente de verdad es `src/stocks/web/ds.py`; esta tabla la resume.

### Tipografía

Epilogue 800 para el nombre y los titulares; Instrument Sans para el texto;
Martian Mono para etiquetas y cifras pequeñas. Todas OFL, en `src/stocks/web/fonts/`.
Foco de teclado: 2 px en el acento.

### Archivos del kit

Todo sale del SVG del símbolo con un comando; nada se retoca a mano.

```bash
uv run scripts/make_brand_kit.py                                # todo el kit
uv run scripts/make_brand_kit.py cover "Título" --shot cap.png  # portada de un vídeo
```

| Pieza | Archivo | Tamaño |
|---|---|---|
| Favicon (pestaña) | `src/stocks/web/assets/favicon.svg` (toro sobre placa oscura), `favicon.ico` | SVG; 16, 32, 48 |
| Icono iOS / PWA | `apple-touch-icon.png`, `icon-192.png`, `icon-512.png`, `icon-maskable-512.png` | 180, 192, 512 |
| Tarjeta al compartir el enlace | `src/stocks/web/assets/og.png` | 1200×630 |
| Avatar de las redes | `docs/brand/avatar-1080.png` | 1080×1080, cabe en el círculo |
| Portada de vídeo | `docs/brand/cover-16x9.png`, `cover-9x16.png` | 1920×1080, 1080×1920 |
| Cabecera X | `docs/brand/banner-x.png` | 1500×500 |
| Cabecera LinkedIn (página) | `docs/brand/banner-linkedin.png` | 1128×191 |
| Cabecera YouTube | `docs/brand/banner-youtube.png` | 2560×1440, texto dentro de 1546×423 |

La portada lleva siempre la app en pantalla: por defecto, el panel de un
fotograma del vídeo de la landing; con `--shot`, una captura del vídeo que toca. Las tarjetas de
compartir de cada respuesta, ticker y guía las dibuja el servidor
(`src/stocks/web/og_image.py`) con el mismo símbolo (`brand_mark.py`).
