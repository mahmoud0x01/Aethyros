<p align="center">
  <a href="https://aethyros.com"><img src="docs/assets/logo.png" alt="Aethyros" width="200"></a>
</p>

<h1 align="center">Aethyros: agente de IA con arquitectura cognitiva</h1>

<p align="center"><b>Tu mismo modelo + una capa cognitiva que se ejecuta en segundo plano = tu modelo hace el mismo trabajo mejor y evoluciona con tus propios proyectos.</b></p>

<p align="center">Agente de IA que añade capacidades cognitivas a tu modelo. Aethyros observa la sesión, interviene cuando importa y recuerda lo que enseña cada proyecto.</p>

<p align="center">
  <a href="https://github.com/mahmoud0x01/Aethyros/stargazers"><img alt="GitHub stars" src="https://img.shields.io/github/stars/mahmoud0x01/Aethyros?style=flat&logo=github&label=stars&color=D4B26A" /></a>
  <a href="https://github.com/mahmoud0x01/Aethyros/releases"><img alt="Latest release" src="https://img.shields.io/github/v/release/mahmoud0x01/Aethyros?style=flat&label=release" /></a>
  <a href="https://www.reddit.com/r/aethyros"><img alt="Reddit" src="https://img.shields.io/badge/reddit-r%2Faethyros-FF4500?style=flat&logo=reddit&logoColor=white" /></a>
  <a href="https://aethyros.com"><img alt="Website" src="https://img.shields.io/badge/website-aethyros.com-D4B26A?style=flat" /></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-16181B?style=flat" /></a>
  <img alt="Platforms" src="https://img.shields.io/badge/platforms-macOS%20%7C%20Linux-25272C?style=flat" />
</p>

<p align="center">
  <a href="README.md">English</a> |
  <a href="README.zh.md">简体中文</a> |
  <a href="README.es.md">Español</a> |
  <a href="README.ru.md">Русский</a> |
  <a href="README.ar.md">العربية</a>
</p>

<p align="center">
  <a href="https://aethyros.com/#compare">
    <img src="docs/assets/session-comparison.svg" alt="Un importador de CSV pierde los ceros iniciales de un identificador. Con cualquier otro agente, tú señalas el problema. Aethyros detecta el bucle, identifica la causa y guía al trabajador hasta que la prueba pasa." width="900">
  </a>
</p>

<p align="center">
  <a href="https://aethyros.com/#demo">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/warehouse-demo.webp">
      <img src="docs/assets/warehouse-demo-zoom.webp" alt="Dos chats de Aethyros. Aethyros aprende a evitar que una reserva de inventario se cuente dos veces y luego guía al agente que añade una importación de recuperación desde CSV." width="900">
    </picture>
  </a>
</p>

---

### Qué es

Aethyros ejecuta dos modelos en tu equipo. El **trabajador** (worker) hace tu tarea con herramientas reales: lee y edita
archivos, ejecuta comandos, busca y descarga páginas web, y usa los servidores MCP que conectes. **Aethyros**, su
cerebro, observa la sesión del trabajador mientras ocurre. Investiga los fallos en segundo plano, revisa el plan,
interviene solo con algo sólido (una nota, una directiva o una pregunta para ti), revisa la respuesta antes de que te
llegue y guarda lo que la sesión enseñó para la siguiente.

- **Modo Aethyros**: el trabajador bajo supervisión, con memoria y aprendizaje.
- **Modo Direct**: solo el trabajador, cuando quieres velocidad y nada más.

La idea central de Aethyros son **ocho inteligencias cognitivas**: su cerebro se construye sobre ellas y cada una despierta en el momento en que hace falta mientras el trabajador se ejecuta.

---

### Ocho inteligencias cognitivas

El cerebro de Aethyros se construye sobre ocho inteligencias cognitivas. Cada una despierta en el momento en que hace falta mientras el trabajador se ejecuta:

| # | Inteligencia | Qué hace |
| --- | --- | --- |
| 1 | **Reconocimiento de patrones** (Pattern recognition) | Reconoce un fallo que ya vio antes y recupera la solución. |
| 2 | **Abstracción** (Abstraction) | Nombra el panorama general cuando empieza una tarea y convierte las sesiones terminadas en principios reutilizables. |
| 3 | **Razonamiento causal** (Causal reasoning) | Encuentra la causa raíz detrás de un fallo, no solo el síntoma. |
| 4 | **Pensamiento sistémico** (Systems thinking) | Rastrea qué toca una edición en otros lugares: efectos secundarios, llamadores rotos, fallos aguas abajo. |
| 5 | **Metacognición** (Metacognition) | Nota cuando el trabajador se atasca, entra en bucle o se aparta de su plan. |
| 6 | **Vigilancia epistémica** (Epistemic vigilance) | Contrasta las afirmaciones con la evidencia (resultados de herramientas, archivos) antes de que una respuesta llegue a ti. |
| 7 | **Flexibilidad cognitiva** (Cognitive flexibility) | Cambia de enfoque cuando el actual deja de funcionar. |
| 8 | **Metarrazonamiento** (Metareasoning) | Decide qué merece la pena pensar: prioridades, y cuánto tiempo y cuántos tokens gastar. |

---

### Funciones

- **Sesión en vivo**: el razonamiento se muestra mientras fluye, con su duración real; cada llamada a una herramienta es
  una tarjeta con su salida y sus cambios; el plan del trabajador aparece como lista de tareas; las preguntas de
  cualquiera de los dos modelos llegan como tarjetas que respondes ahí mismo.
- **Permisos a tu manera**: en *Ask* (preguntar) cada comando, edición de archivo y acción del navegador espera tu
  aprobación en su tarjeta; en *Full access* (acceso total) todas se aprueban durante el turno. Cámbialo cuando quieras
  desde la barra de mensajes.
- **Un cerebro que mantiene el ritmo**: los fallos menores (una página que devolvió 404, una búsqueda vacía) se anotan
  sin investigarse; las investigaciones comparten el número de espacios que elijas, se ejecutan por prioridad y cada
  una tiene un presupuesto de tiempo y de llamadas a herramientas.
- **Un contexto que puedes ver**: un anillo en la barra de mensajes muestra cuánto se ha llenado la conversación;
  Aethyros la compacta antes de tu siguiente mensaje cuando supera el porcentaje que fijes, o cuando pulsas
  *Compact now*.
- **Memoria**: las lecciones de las sesiones terminadas (causas raíz, soluciones, datos del proyecto) vuelven cuando una
  tarea posterior toca el mismo terreno. Puedes leerlas y olvidarlas.
- **Cualquier modelo**: conecta un proveedor con su clave de API o añade cualquier endpoint compatible con OpenAI.
  Elige el nivel de razonamiento de cada modelo cuando el proveedor lo ofrezca.
- **Adjuntos**: arrastra o pega archivos, carpetas e imágenes en la barra de mensajes.
- **Primero local**: todo se ejecuta en `127.0.0.1` con un PostgreSQL integrado; tus datos se quedan en `~/.aethyros`.

---

### Instalación

**macOS** (macOS 26 o posterior, Intel; funciona en Apple silicon mediante Rosetta 2): descarga `Aethyros-1.0.0-macOS-x64.zip` desde la página de [Releases](https://github.com/mahmoud0x01/Aethyros/releases), descomprímelo y mueve `Aethyros.app` a Aplicaciones. La app aún no está notarizada, así que macOS la bloquea en el primer inicio: abre **Ajustes del Sistema → Privacidad y seguridad** y pulsa **Abrir igualmente** (Open Anyway), o ejecuta:

```bash
xattr -dr com.apple.quarantine /Applications/Aethyros.app
```

**Linux** (x86_64, glibc 2.39 o posterior: Ubuntu 24.04, Debian 13, Fedora 40 y más recientes): descarga `Aethyros-1.0.0-x86_64.AppImage` desde la página de Releases y ejecuta:

```bash
chmod +x Aethyros-1.0.0-x86_64.AppImage && ./Aethyros-1.0.0-x86_64.AppImage
```

Cada release incluye adjunto un archivo `SHA256SUMS` para verificar tu descarga.

En el primer inicio, abre **Settings** (Ajustes), conecta un proveedor con su clave de API y elige un modelo en la parte
superior de la ventana.

---

### Compilar desde el código fuente

Necesitas [Bun](https://bun.sh) 1.3.14, Node.js 22 o posterior y Python 3.12. Clona el repositorio y ejecuta:

```bash
bun install --ignore-scripts
cd packages/opencode && bun script/build-node.ts                       # the Aethyros Engine
cd ../desktop && ./node_modules/.bin/vite build --config sidecar.vite.config.ts
```

**App de macOS** (Xcode 26 / Swift 6.2):

```bash
cd packages/desktop-native
Scripts/package-macos.sh ~/Desktop/Aethyros.app     # builds, assembles and signs the app
```

**AppImage de Linux** (Rust, [uv](https://docs.astral.sh/uv/) y los paquetes de desarrollo de WebKitGTK):

```bash
sudo apt install libwebkit2gtk-4.1-dev libgtk-3-dev librsvg2-dev libayatana-appindicator3-dev patchelf file
packages/desktop-linux/build.sh
```

**Pruebas del servicio**:

```bash
cd packages/aethyros && uv run pytest -q tests
```

Consulta la [guía para desarrolladores](docs/aethyros/README.md) y la [arquitectura](docs/aethyros/ARCHITECTURE.md)
para ver cómo encajan las piezas.

---

### Cómo funciona

```
 You ──▶ Aethyros app ──▶ Aethyros service (Python, embedded PostgreSQL)
                                │
                                ├─▶ Worker session ──┐
                                │                    ├──▶ Aethyros Engine ──▶ your model provider
                                └─▶ Brain sessions ──┘     (tools, MCP, sessions, compaction)
```

| Parte | Dónde | Qué hace |
| --- | --- | --- |
| Motor de Aethyros | `packages/opencode`, `packages/desktop` | Ejecuta las sesiones de los modelos con herramientas, permisos, servidores MCP y compactación en un puerto local. |
| Servicio de Aethyros | `packages/aethyros` | Ejecuta cada turno: el trabajador, las perspectivas del cerebro, las reglas, la memoria y el aprendizaje; guarda la traza. |
| App de macOS | `packages/desktop-native` | La interfaz nativa en SwiftUI. |
| App de Linux | `packages/desktop-linux` | La interfaz web en una ventana de Tauri, con el anfitrión que inicia el motor y el servicio. |

---

### Comunidad

- Reddit: [r/aethyros](https://www.reddit.com/r/aethyros)
- Sitio web: [aethyros.com](https://aethyros.com)
- Errores e ideas: [Issues](https://github.com/mahmoud0x01/Aethyros/issues)

Las contribuciones son bienvenidas; lee primero [CONTRIBUTING.md](CONTRIBUTING.md). Para informar de un problema de
seguridad, consulta [SECURITY.md](SECURITY.md).

---

### Sé un contribuidor temprano

Aethyros está en la versión 1.0, y quienes se unen ahora influyen en hacia dónde va. Hay dos formas de entrar:

- **Abre un pull request útil**: correcciones, pruebas nuevas, documentación, traducciones, trabajo de plataforma. Lee [CONTRIBUTING.md](CONTRIBUTING.md) y, para cualquier cambio grande, empieza con un issue para acordar antes el enfoque.
- **Únete a [r/aethyros](https://www.reddit.com/r/aethyros)**: comparte ideas, informa de errores, muestra sesiones en las que Aethyros ayudó o estorbó, y conversa sobre hacia dónde debería ir. Los errores también pueden ir a [GitHub Issues](https://github.com/mahmoud0x01/Aethyros/issues).

Los primeros contribuidores aparecen aquí:

<p align="center">
  <a href="https://github.com/mahmoud0x01/Aethyros/graphs/contributors"><img src="https://contrib.rocks/image?repo=mahmoud0x01/Aethyros" alt="Contributors" /></a>
</p>

Si Aethyros te resulta útil, una [estrella en GitHub](https://github.com/mahmoud0x01/Aethyros) ayuda a que otros lo encuentren.

---

### Licencia

Aethyros se publica bajo la [licencia MIT](LICENSE). Incluye software de terceros bajo sus propias licencias; consulta
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
