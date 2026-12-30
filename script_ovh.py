#!/usr/bin/env python3
# Copyright 2025 David C.G. (CodeForUsers)
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Actualiza el registro A, y si se pide el AAAA, de un nombre en OVH."""

import ipaddress
import json
import os
import sys
import tempfile
import time
from typing import Dict, List, Optional

import ovh
import requests
from dotenv import load_dotenv

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_ENV = os.path.join(SCRIPT_DIR, "configuracion.env")
CABECERAS = {"User-Agent": "ovh-dns-updater/1.1"}


class ConfigError(Exception):
    """Falta un dato de configuración o no es válido."""


class UpdateError(Exception):
    """No se puede actualizar el DNS con seguridad."""


def getenv_bool(name: str, default: bool = False) -> bool:
    valor = os.getenv(name, "").strip().lower()
    if not valor:
        return default
    if valor in {"1", "true", "yes", "y", "on"}:
        return True
    if valor in {"0", "false", "no", "n", "off"}:
        return False
    raise ConfigError(f"{name} tiene que ser 0 o 1.")


def getenv_int(name: str, default: int) -> int:
    bruto = os.getenv(name, "").strip()
    if not bruto:
        return default
    try:
        valor = int(bruto)
    except ValueError as exc:
        raise ConfigError(f"{name} tiene que ser un entero.") from exc
    if valor < 0:
        raise ConfigError(f"{name} no puede ser negativo.")
    return valor


def required(name: str) -> str:
    valor = os.getenv(name, "").strip()
    if not valor:
        raise ConfigError(f"Falta la variable {name}.")
    return valor


def normalizar_zona(zona: str) -> str:
    return zona.strip().rstrip(".").lower()


def normalizar_subdominio(valor: Optional[str]) -> str:
    valor = (valor or "").strip().rstrip(".")
    if valor in {"", "@"}:
        return ""
    return valor


def nombre_completo(zona: str, subdominio: str) -> str:
    return f"{subdominio}.{zona}" if subdominio else zona


def parsear_ip(texto: str, version: int) -> Optional[str]:
    try:
        ip = ipaddress.ip_address(texto.strip())
    except ValueError:
        return None
    if ip.version != version:
        return None
    if ip.is_unspecified or ip.is_loopback or ip.is_multicast or ip.is_link_local:
        return None
    return str(ip)


def obtener_ip_publica(url: str, version: int) -> Optional[str]:
    etiqueta = "IPv4" if version == 4 else "IPv6"
    try:
        respuesta = requests.get(url, timeout=10, headers=CABECERAS)
        respuesta.raise_for_status()
    except requests.RequestException as exc:
        print(f"No se pudo obtener la {etiqueta}: {exc}", file=sys.stderr)
        return None

    ip = parsear_ip(respuesta.text, version)
    if ip is None:
        print(f"La {etiqueta} recibida no es válida: {respuesta.text.strip()}", file=sys.stderr)
    return ip


def cargar_estado(ruta: str) -> Dict[str, str]:
    try:
        with open(ruta, encoding="utf-8") as fichero:
            datos = json.load(fichero)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        print(f"No se pudo leer el estado en {ruta}. Se consultará OVH.", file=sys.stderr)
        return {}
    return datos if isinstance(datos, dict) else {}


def guardar_estado(ruta: str, estado: Dict[str, str]) -> None:
    directorio = os.path.dirname(ruta)
    if directorio:
        os.makedirs(directorio, exist_ok=True)
        destino_dir = directorio
    else:
        destino_dir = "."

    fd, temporal = tempfile.mkstemp(prefix=".state-", dir=destino_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fichero:
            json.dump(estado, fichero)
            fichero.flush()
            os.fsync(fichero.fileno())
        os.replace(temporal, ruta)
    except Exception:
        try:
            os.unlink(temporal)
        except OSError:
            pass
        raise


def cliente_ovh() -> ovh.Client:
    return ovh.Client(
        endpoint=os.getenv("OVH_ENDPOINT", "ovh-eu").strip() or "ovh-eu",
        application_key=required("OVH_APP_KEY"),
        application_secret=required("OVH_APP_SECRET"),
        consumer_key=required("OVH_CONSUMER_KEY"),
    )


def registro_coincide(registro: dict, tipo: str, subdominio: str) -> bool:
    tipo_real = str(registro.get("fieldType") or "")
    sub_real = registro.get("subDomain") or ""
    return tipo_real == tipo and sub_real == subdominio


def listar_registros_exactos(cliente, zona: str, subdominio: str, tipo: str) -> List[dict]:
    ids = cliente.get(
        f"/domain/zone/{zona}/record",
        fieldType=tipo,
        subDomain=subdominio,
    )
    encontrados = []
    for registro_id in ids or []:
        registro = cliente.get(f"/domain/zone/{zona}/record/{registro_id}")
        if registro_coincide(registro, tipo, subdominio):
            encontrados.append(registro)
    return encontrados


def upsert_registro(cliente, zona: str, subdominio: str, tipo: str, ip: str, ttl: int) -> str:
    coincidencias = listar_registros_exactos(cliente, zona, subdominio, tipo)
    nombre = nombre_completo(zona, subdominio)
    if len(coincidencias) > 1:
        raise UpdateError(
            f"Hay {len(coincidencias)} registros {tipo} para {nombre}. Deja uno solo antes de actualizar."
        )

    if not coincidencias:
        cliente.post(
            f"/domain/zone/{zona}/record",
            fieldType=tipo,
            subDomain=subdominio,
            target=ip,
            ttl=ttl,
        )
        return "created"

    actual = coincidencias[0]
    ttl_actual = actual.get("ttl")
    mismo_ttl = int(ttl if ttl_actual is None else ttl_actual) == ttl
    if actual.get("target") == ip and mismo_ttl:
        return "unchanged"

    cliente.put(
        f"/domain/zone/{zona}/record/{actual['id']}",
        target=ip,
        ttl=ttl,
    )
    return "updated"


def ips_sin_cambio(estado: Dict[str, str], ipv4: str, ipv6: Optional[str], quiere_ipv6: bool) -> bool:
    if estado.get("last_ipv4") != ipv4:
        return False
    if not quiere_ipv6:
        return True
    return bool(ipv6) and estado.get("last_ipv6") == ipv6


def cargar_entorno(ruta: str) -> None:
    if not os.path.isfile(ruta):
        raise ConfigError(
            f"No se encontró el archivo de entorno: {ruta}. Copia configuracion.env.example."
        )
    load_dotenv(dotenv_path=ruta)


def main() -> int:
    try:
        cargar_entorno(os.getenv("OVH_ENV_FILE", DEFAULT_ENV))
        zona = normalizar_zona(required("OVH_ZONE"))
        subdominio = normalizar_subdominio(os.getenv("OVH_SUBDOMAIN", ""))
        ttl = getenv_int("OVH_TTL", 300)
        quiere_ipv6 = getenv_bool("WANT_IPV6", False)
        forzar = getenv_bool("FORCE_REMOTE_CHECK", False)
        ruta_estado = os.getenv("STATE_FILE", "/var/lib/ovh_dns_updater/state.json").strip()
        servicio_v4 = os.getenv("IP_SERVICE_V4", "https://api.ipify.org").strip()
        servicio_v6 = os.getenv("IP_SERVICE_V6", "https://api6.ipify.org").strip()
        cliente = cliente_ovh()
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"No se pudo crear el cliente de OVH: {exc}", file=sys.stderr)
        return 5

    ipv4 = obtener_ip_publica(servicio_v4, 4)
    if ipv4 is None:
        return 3

    ipv6 = None
    ipv6_fallida = False
    if quiere_ipv6:
        ipv6 = obtener_ip_publica(servicio_v6, 6)
        ipv6_fallida = ipv6 is None

    estado = cargar_estado(ruta_estado)
    ahora = time.strftime("%Y-%m-%d %H:%M:%S")
    nombre = nombre_completo(zona, subdominio)

    if not forzar and not ipv6_fallida and ips_sin_cambio(estado, ipv4, ipv6, quiere_ipv6):
        extra = f" AAAA={ipv6}" if ipv6 else ""
        print(f"[{ahora}] Sin cambios: {nombre} A={ipv4}{extra}")
        return 0

    acciones = []
    hubo_cambio = False
    try:
        accion_v4 = upsert_registro(cliente, zona, subdominio, "A", ipv4, ttl)
        acciones.append(f"A:{accion_v4}")
        if accion_v4 in {"created", "updated"}:
            hubo_cambio = True

        if quiere_ipv6 and ipv6:
            accion_v6 = upsert_registro(cliente, zona, subdominio, "AAAA", ipv6, ttl)
            acciones.append(f"AAAA:{accion_v6}")
            if accion_v6 in {"created", "updated"}:
                hubo_cambio = True

        if hubo_cambio:
            cliente.post(f"/domain/zone/{zona}/refresh")
    except UpdateError as exc:
        print(str(exc), file=sys.stderr)
        return 4
    except ovh.APIError as exc:
        print(f"Error OVH: {exc}", file=sys.stderr)
        return 4
    except Exception as exc:
        print(f"No se pudo actualizar el DNS: {exc}", file=sys.stderr)
        return 5

    estado["last_ipv4"] = ipv4
    if quiere_ipv6 and ipv6:
        estado["last_ipv6"] = ipv6
    estado["last_run"] = ahora
    try:
        guardar_estado(ruta_estado, estado)
    except OSError as exc:
        print(f"El DNS se actualizó, pero no se pudo guardar el estado: {exc}", file=sys.stderr)
        return 5

    extra = f", AAAA {ipv6}" if ipv6 else ""
    print(f"[{ahora}] {nombre} -> A {ipv4}{extra} | TTL {ttl} | {', '.join(acciones)}")
    return 3 if ipv6_fallida else 0


if __name__ == "__main__":
    sys.exit(main())
