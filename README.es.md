# Back In Time para GNOME (GTK4 + libadwaita)

[![Hay cosas que solo pasan una vez: Back In Time para GNOME](web/src/assets/og-es.jpg)](https://backintime.cloudless.club/es/)

**¿Acabas de llegar? Empieza por [backintime.cloudless.club](https://backintime.cloudless.club/es/).**
Cuenta para qué sirve la aplicación, sin tecnicismos, y te deja recorrer la
historia de una carpeta en el navegador antes de instalar nada. Está en los
mismos 14 idiomas que la aplicación.

Interfaz nativa de GNOME para [Back In Time](https://github.com/bit-team/backintime).
No reimplementa el motor: importa `common/` de Back In Time y maneja
`config.Config`, `snapshots.Snapshots` y `snapshotlog.SnapshotLog` igual que el
cliente Qt.

[English version](README.md)

## Compatibilidad

Funciona con las dos series del núcleo. Lo que un núcleo sabe hacer no se deduce
de su número de versión, así que estos son los motores realmente medidos, cada
uno en un contenedor limpio:

| Núcleo | De dónde sale | Modos de instantánea que ofrece |
|---|---|---|
| 1.5.5 | Debian 13 | local, ssh, local_encfs, ssh_encfs |
| 1.7.0 | AUR, Fedora 45 | local, local_gocryptfs, ssh, local_encfs, ssh_encfs |
| 2.0.0-rc2 | tag de upstream, `packaging/backintime-cli-2.0` | local, local_gocryptfs, ssh, ssh_gocryptfs |

Gocryptfs llegó durante la serie 1.x, no con la 2.0, y 1.7.0 lo ofrece sobre
rutas locales pero no sobre SSH, así que la interfaz le pregunta al núcleo qué
implementa y nunca compara versiones.

Lo que la interfaz ofrece para un perfil **nuevo** es más estrecho que esa tabla,
y a propósito: los modos que el núcleo implementa, menos los que no sabe
conducir, menos EncFS, menos lo que el propio núcleo etiqueta como `DEPRECATED`
en su tabla. Upstream terminó de retirar EncFS
([#1734](https://github.com/bit-team/backintime/issues/1734)) y el núcleo 2.0
borra esos perfiles al arrancar; 1.7.0 marca su propio modo gocryptfs como un
montaje directo obsoleto. Así que en un núcleo 1.x un perfil nuevo es local o
SSH. Los perfiles EncFS existentes se siguen listando, nombrando y restaurando:
quitar un formato de la oferta no es lo mismo que abandonar a quien ya lo usa.

La interfaz detecta el núcleo al arrancar: monta el destino con el gestor de
montajes de 2.0 cuando
existe y carga la configuración con el propio ayudante de línea de órdenes del
núcleo, para que 2.0 pueda migrar perfiles de versiones anteriores. Los perfiles
Gocryptfs necesitan el binario `gocryptfs` instalado.

## Requisitos

- Python 3.11+ con PyGObject (`python3-gi`). Back In Time 2.0 pide Python 3.13+
- GTK 4.8+ y libadwaita 1.2+ (`gir1.2-gtk-4.0`, `libadwaita-1-0`, `gir1.2-adw-1`)
- `backintime-common` instalado (recomendado) o una copia del repositorio

## Instalación

Cada versión publica un paquete por distribución, construido e instalado en un
contenedor limpio de esa misma distribución antes de publicarse: las
dependencias las resuelve su propio gestor de paquetes y la aplicación se
arranca bajo Xvfb, así que lo que cuelga de una release lo ha instalado al menos
una vez algo que no es el equipo del autor.

### Debian y Ubuntu

```bash
sudo apt install ./backintime-gnome_*_all.deb
```

`apt` se trae el motor (`backintime-common`) y la pila de GTK. Debian 13 viene
con Back In Time 1.5.5, cuyo motor no sabe nada de gocryptfs, así que allí el
asistente de bienvenida no ofrece el alta guiada de cifrado y explica por qué.
Lo demás funciona igual. El "Acerca de" dice qué motor ha encontrado, que es la
forma más rápida de saber en cuál de las dos series estás.

### Fedora

```bash
sudo dnf install ./backintime-gnome-*.noarch.rpm
```

Fedora trae Back In Time 1.7.0 como `backintime-common`, y `dnf` lo instala con
el paquete.

### Arch Linux

```bash
paru -S backintime-gnome
```

Eso instala [el paquete del AUR](https://aur.archlinux.org/packages/backintime-gnome)
y el motor del que depende, `backintime-cli`, que aporta `common/` sin la interfaz
Qt6. Allí Arch distribuye 1.7.0, así que los perfiles cifrados funcionan sobre
rutas locales pero no sobre SSH.

Construirlo a mano sigue mereciendo documentación, porque es la manera de usar el
motor 2.0, que el AUR no distribuye. Hay tres formas de conseguir ese motor.

**1. Este repositorio, serie 2.0** (el AUR distribuye 1.7.0 hoy):

```bash
git clone https://github.com/gnacho/backintime-gnome
cd backintime-gnome/packaging/backintime-cli-2.0
makepkg -si
cd ../aur
makepkg -si
```

El paquete del núcleo es `backintime-cli-2.0` (2.0.0-rc2, construido desde el
tag de upstream). Declara `provides`, `conflicts` y `replaces` sobre
`backintime-cli`, así que satisface la dependencia de la interfaz y sustituye al
paquete estable.

**2. AUR, 1.7.0 estable**:

```bash
paru -S --asdeps backintime-cli
makepkg -si        # desde packaging/aur
```

Allí `backintime-cli` es un paquete *split*: su repositorio del AUR está vacío y
el `PKGBUILD` vive en el paquete base `backintime`, así que sin ayudante es
`git clone https://aur.archlinux.org/backintime.git`. Este motor ofrece perfiles
cifrados sobre rutas locales, pero no sobre SSH.

**3. Rama git del AUR**: `paru -S --asdeps backintime-cli-git` sigue `dev` y
también declara `provides` y `conflicts` sobre `backintime-cli`.

Sin instalar nada, se puede apuntar la interfaz a una copia del núcleo:

```bash
BACKINTIME_COMMON=/ruta/a/backintime-2.0.0-rc2/common backintime-gnome
```

Instala `/usr/bin/backintime-gnome` y la entrada de menú *Back In Time para GNOME*.

Los paquetes opcionales habilitan los modos de programación automática:

- `cronie` aporta `crontab` para las programaciones basadas en cron. Después de
  instalarlo, hay que habilitar su servicio con
  `sudo systemctl enable --now cronie.service`.
- `backintime` aporta el servicio D-Bus para las programaciones basadas en udev
  con el núcleo estable 1.x. También instala la interfaz Qt6, así que no hace
  falta salvo que se use ese modo.

## Ejecución

```bash
./backintime-gnome
```

`--first-run` abre el asistente aunque el perfil ya tenga carpetas y destino,
también cuando ya hay una instancia abierta. `--help` imprime las opciones del
lanzador. Sin un respaldo configurado, la primera ventana ofrece las dos formas
de empezar: configurar uno o conectar con uno que ya existe.

Si el motor no está en la ruta estándar:

```bash
BACKINTIME_COMMON=/ruta/a/backintime/common ./backintime-gnome
```

Orden de búsqueda de `common/`: `$BACKINTIME_COMMON`,
`~/.local/share/backintime-gnome/common`, `/usr/share/backintime/common`,
`/usr/local/share/backintime/common` y `../backintime/common` (desarrollo).

## Idiomas

El castellano es el idioma fuente: las cadenas viven en el código y una sesión
en castellano no necesita catálogo. Los demás idiomas tienen su catálogo en
`po/`, y el paquete los instala en `/usr/share/locale`.

La interfaz está en 14 idiomas: español, inglés, alemán, francés, italiano,
portugués de Brasil, neerlandés, polaco, ruso, ucraniano, sueco, turco, japonés
y chino simplificado. Un texto que aún no esté traducido sale en inglés.

Todas las traducciones, menos el español y el inglés, las ha hecho una máquina
y no las ha revisado ningún nativo. Si un texto suena mal, abre una issue o envía
un pull request con el `.po` corregido.

`BACKINTIME_GNOME_LANG` fuerza el idioma con independencia del idioma de la
sesión (por ejemplo `BACKINTIME_GNOME_LANG=en ./backintime-gnome`).

Las capturas de este README están hechas con la interfaz en inglés. Las
castellanas están en `capturas/es/`.

Para añadir un idioma:

```bash
cp po/en.po po/cs.po          # traduce los msgstr
./po/update-po.sh             # regenera la plantilla y fusiona
./po/update-po.sh --build     # compila po/locale/, que es lo que lee una copia del repo
```

## Funciones

La interfaz gira alrededor de dos preguntas: *¿está todo protegido ahora mismo?*
y *¿cómo estaban mis archivos hace tres días?*.

- **Modo presente**: tarjeta de estado con la última y la próxima instantánea,
  número de carpetas vigiladas, puntos en el tiempo, espacio libre en el destino
  y la retención configurada. El anillo se pone ámbar cuando la última
  instantánea falló.
- **Modo tiempo**: la ventana cambia a tema oscuro, muestra la fecha del punto
  que estás visitando y marca las entradas que cambiaron o desaparecieron en la
  instantánea siguiente. La línea de tiempo de abajo se mueve entre puntos,
  tiene un botón de reproducción para recorrer la historia y "Volver al
  presente".
- **Navegador**: rejilla (por defecto) o lista, migas de pan, insignias de
  cambio y barra de acciones flotante con restaurar, comparar y parar la copia.
  Las insignias se cachean por punto y carpeta y se calculan fuera del hilo
  principal en carpetas grandes.
- **Buscador**: a partir de dos caracteres, el buscador recorre todo el punto en
  el tiempo en un worker y lista las coincidencias con su carpeta, en vez de
  filtrar solo la carpeta en pantalla. Las rutas se muestran relativas a la
  carpeta copiada (`Documentos/informe.odt`), nunca la ruta completa `/home/...`.
- **Crear copia**: ejecuta `Snapshots.backup(force=True)` en un hilo con un
  diálogo de progreso que lee `takeSnapshotMessage()` para la etapa y, cuando
  rsync lo informa, un porcentaje con el tiempo estimado: la copia es un único
  rsync sobre todas las carpetas incluidas, así que la barra no reinicia.
  **Parar la copia** mata
  el rsync hijo, el núcleo marca la instantánea parcial como fallida y la
  ventana la descarta (no se guarda nada). **Seguir en segundo plano** cierra el
  diálogo y sigue trabajando, con un aviso al terminar. Cerrar la ventana o
  pulsar Ctrl+Q durante una copia pregunta antes: esperar a que termine, pararla
  y salir, o cancelar el cierre. Ctrl+S.
- **Restaurar**: diálogo con ubicación original u otra carpeta, copia
  `.backup.AAAAMMDD`, `--update` y borrado de archivos nuevos. Llama al
  `Snapshots.restore()` real. Mientras corre muestra el archivo en el que va
  rsync y, cuando rsync lo informa, un porcentaje con el tiempo estimado; se
  puede parar o dejar en segundo plano. Al pararla se queda lo que ya estuviera
  escrito, y la app lo dice antes y después. Ctrl+R.
- **Borrar instantánea**: confirmación destructiva + `Snapshots.remove()`.
- **Registro**: visor de `takesnapshot_N.log` con filtro de Info, Aviso y Error.
- **Comparar**: diff unificado integrado entre el archivo de la instantánea y el
  anterior (doble clic en un archivo mientras se navega un punto en el tiempo).
- **Aviso de retención**: cuando hay instantáneas fuera de la retención
  configurada, la app dice cuántas son y, para los archivos que solo existen
  ahí, si se perderían o ya tienen una versión más reciente. Menú: *Revisar
  retención*. La fecha de corte y las reglas de borrado salen del núcleo
  (conservar la más antigua, conservar las nombradas) y el análisis lo dice
  cuando no puede leerlo todo. Cuando el núcleo responde 1/1/1 como fecha de
  corte, la política no se aplica nunca, y la app lo detecta y lo dice: pasa con
  la retención desactivada y con cualquier unidad para la que el núcleo no
  calcula fecha (2.0.0-rc2 solo resuelve días, semanas y años,
  `config.py:_remove_old_snapshots_date`). Esas tres son las únicas unidades que
  se ofrecen, por lo mismo.
- **Montajes y perfiles**: los destinos SSH y cifrados siguen montados mientras
  la app está abierta, así que navegar un punto en el tiempo funciona; el perfil
  seleccionado se recuerda entre reinicios en
  `~/.config/backintime-gnome/state.ini`.
- **Cifrado guiado, local o por SSH**: el asistente y la hoja de ajustes pueden
  crear un perfil Gocryptfs con el núcleo 2.0, en una carpeta de este equipo o
  en un servidor remoto. La app valida la contraseña, inicializa el destino con
  el gestor de montajes de Back In Time, comprueba la ruta descifrada de las
  instantáneas y solo entonces persiste el perfil. Las contraseñas no pasan
  nunca a la configuración ni a los registros de la aplicación. Se aceptan destinos
  Gocryptfs ya existentes y se rechaza un directorio no vacío sin
  `gocryptfs.conf`. Con un destino remoto la carpeta se inspecciona por SSH
  *antes* de escribir nada, así que una carpeta ocupada se rechaza con palabras
  en vez de escribir medio perfil y deshacerlo; un servidor desconocido detiene
  el flujo y enseña su huella para compararla, y nada se acepta en nombre del
  usuario. Si el alta falla, el modo, el destino, los campos del servidor y la
  contraseña guardada quedan como estaban.
- **Hoja de ajustes**: carpetas vigiladas, frecuencia, avisos de fallo, destino,
  cifrado y retención arriba; exclusiones, SSH, borrado inteligente, sumas de
  comprobación, ACL, atributos extendidos, nivel de registro y perfiles plegados
  en desplegables (`rsyncOptions` y `bwlimit` no se exponen). La ventana de
  *Gestionar perfiles* (programación con su hora, día de la semana u horas a
  medida, udev, comprobaciones de SSH, autoeliminar y los interruptores
  avanzados) queda a un clic, y además de cambiar de perfil permite crear,
  renombrar y borrar perfiles. El perfil principal solo se puede renombrar: el
  núcleo lo vuelve a poner con su nombre por defecto cada vez que lee la
  configuración. Borrar un perfil elimina su configuración y deja sus
  instantáneas en el disco, y la confirmación lo dice antes y después. Al elegir
  allí un modo cifrado, local o SSH, se abre el mismo flujo guiado en vez de
  guardar el modo sin credenciales.
- **Conectar con un respaldo existente**: eliges la carpeta o el disco y la app
  encuentra lo que Back In Time guardó allí, también desde otro equipo o usuario,
  y recupera las carpetas, exclusiones y retención guardadas con él. Las copias
  automáticas quedan desactivadas hasta que las actives, porque el otro equipo
  puede seguir escribiendo ahí.
- **Asistente de primer arranque**: carpetas, frecuencia, destino, resumen y la
  primera copia con progreso en vivo.
- El color de acento y el tema claro/oscuro siguen al escritorio en modo presente; el modo tiempo es
  siempre oscuro. Atajos: Ctrl+, Ctrl+S Ctrl+R Ctrl+Q, Izquierda/Derecha para
  moverse entre puntos y Escape para volver al presente.

## Capturas

![Ventana principal](capturas/es/ventana-principal.png)

![Viaje en el tiempo](capturas/es/viaje-en-el-tiempo.png)

![Búsqueda](capturas/es/busqueda.png)

![Ajustes](capturas/es/ajustes.png)

Alta de un perfil cifrado en un servidor remoto. El servidor, la carpeta y la
clave se escriben aquí, la contraseña no sale de este equipo y las copias
viajan ya cifradas:

![Copia cifrada por SSH](capturas/es/cifrado.png)

## Hoja de ruta

- Vista de diff con herramienta externa configurable (`meld`).
- Empaquetado Meson/Flatpak.

## Notas

- **Base GTK 4.8 / libadwaita 1.2** (Debian 12): no usa `AdwDialog`,
  `AdwToolbarView`, `AdwAlertDialog` ni `AdwSpinRow` (esos piden GTK 4.10 /
  Adw 1.5+). La base se comprueba, no se recuerda: `tests/ui_floor.py` lee de
  los GIR la versión en la que apareció cada símbolo de GTK y libadwaita que
  usa el código, y la suite falla si los paquetes declaran un mínimo menor
  que el necesario. Estuvo sin comprobar nueve versiones, durante las cuales
  los paquetes se instalaban en Debian 12 y morían antes de abrir ventana.
- Licencia: GPL-2.0+ (la misma que Back In Time).
