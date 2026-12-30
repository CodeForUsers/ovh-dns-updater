# OVH DNS Updater

Actualiza los registros A y AAAA de una zona OVH cuando cambia la IP pública del equipo. Sirve para un dominio o subdominio con IP dinámica.

## Requisitos

- Python 3.9 o superior
- Una clave de API de OVH con permiso sobre la zona DNS

## Instalación

```bash
git clone https://github.com/CodeForUsers/ovh-dns-updater.git
cd ovh-dns-updater
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp configuracion.env.example configuracion.env
```

Rellena `configuracion.env` con la clave, el secreto, el consumer key y la zona. Deja `OVH_SUBDOMAIN` vacío, o pon `@`, para actualizar la raíz del dominio. El script solo toca ese nombre.

```bash
chmod 600 configuracion.env
```

No subas `configuracion.env` a un repositorio.

## Uso

```bash
python3 script_ovh.py
```

Si el archivo de entorno está en otra ruta:

```bash
OVH_ENV_FILE=/etc/ovh-dns-updater.env python3 script_ovh.py
```

El script guarda la última IP en `STATE_FILE`. Si no ha cambiado, no llama a OVH. Con `FORCE_REMOTE_CHECK=1` consulta la zona en cada ejecución.

## Cron

```bash
*/5 * * * * OVH_ENV_FILE=/etc/ovh-dns-updater.env /ruta/al/venv/bin/python /ruta/script_ovh.py >> "$HOME/ovh_dns_updater.log" 2>&1
```

## Pruebas

```bash
python3 -m unittest discover -s tests
```

## Notas

- Si hay más de un registro A o AAAA para el mismo nombre, el script se detiene y no modifica ninguno.
- Una IPv4 o IPv6 privada, local o mal formada se rechaza.
- Si pides IPv6 y no se puede obtener, el registro A sí se actualiza y el proceso termina con error.

## Licencia

Apache 2.0. Ver [LICENSE](LICENSE).
