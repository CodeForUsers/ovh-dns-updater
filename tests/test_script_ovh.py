import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import script_ovh


class FakeOvh:
    def __init__(self, registros):
        self.registros = {registro["id"]: dict(registro) for registro in registros}
        self.puts = []
        self.posts = []

    def get(self, ruta, **params):
        if ruta.endswith("/record"):
            ids = []
            filtro_tipo = params.get("fieldType")
            filtro_sub = params.get("subDomain")
            for registro in self.registros.values():
                tipo = registro["fieldType"]
                sub = registro.get("subDomain") or ""
                if filtro_tipo and filtro_tipo not in tipo:
                    continue
                if filtro_sub is not None and filtro_sub.lower() not in sub.lower():
                    continue
                ids.append(registro["id"])
            return ids
        registro_id = int(ruta.rsplit("/", 1)[-1])
        return dict(self.registros[registro_id])

    def put(self, ruta, **payload):
        registro_id = int(ruta.rsplit("/", 1)[-1])
        self.registros[registro_id].update(payload)
        self.puts.append((registro_id, payload))

    def post(self, ruta, **payload):
        self.posts.append((ruta, payload))
        if ruta.endswith("/record"):
            nuevo_id = max(self.registros, default=0) + 1
            self.registros[nuevo_id] = {"id": nuevo_id, **payload}
            return self.registros[nuevo_id]
        return None


class ParseoIpTests(unittest.TestCase):
    def test_acepta_ips_reales(self):
        self.assertEqual(script_ovh.parsear_ip("8.8.8.8", 4), "8.8.8.8")
        self.assertEqual(script_ovh.parsear_ip("2001:db8::1", 6), "2001:db8::1")

    def test_rechaza_basura(self):
        self.assertIsNone(script_ovh.parsear_ip("8.8.8", 4))
        self.assertIsNone(script_ovh.parsear_ip("1.2.3.4.5", 4))
        self.assertIsNone(script_ovh.parsear_ip("hello:world", 6))
        self.assertIsNone(script_ovh.parsear_ip("127.0.0.1", 4))
        self.assertIsNone(script_ovh.parsear_ip("::1", 6))


class SubdominioTests(unittest.TestCase):
    def test_raiz(self):
        self.assertEqual(script_ovh.normalizar_subdominio(""), "")
        self.assertEqual(script_ovh.normalizar_subdominio("@"), "")
        self.assertEqual(script_ovh.nombre_completo("ejemplo.com", ""), "ejemplo.com")


class UpsertTests(unittest.TestCase):
    def test_raiz_no_toca_otros_a(self):
        cliente = FakeOvh(
            [
                {"id": 1, "fieldType": "A", "subDomain": "", "target": "1.1.1.1", "ttl": 300},
                {"id": 2, "fieldType": "A", "subDomain": "www", "target": "9.9.9.9", "ttl": 300},
                {"id": 3, "fieldType": "AAAA", "subDomain": "", "target": "2001:db8::1", "ttl": 300},
            ]
        )

        resultado = script_ovh.upsert_registro(cliente, "ejemplo.com", "", "A", "8.8.8.8", 300)

        self.assertEqual(resultado, "updated")
        self.assertEqual(cliente.registros[1]["target"], "8.8.8.8")
        self.assertEqual(cliente.registros[2]["target"], "9.9.9.9")
        self.assertEqual(cliente.registros[3]["target"], "2001:db8::1")
        self.assertEqual(cliente.puts, [(1, {"target": "8.8.8.8", "ttl": 300})])

    def test_subdominio_no_coincide_por_parecido(self):
        cliente = FakeOvh(
            [
                {"id": 1, "fieldType": "A", "subDomain": "casa", "target": "1.1.1.1", "ttl": 300},
                {"id": 2, "fieldType": "A", "subDomain": "casa2", "target": "9.9.9.9", "ttl": 300},
            ]
        )

        script_ovh.upsert_registro(cliente, "ejemplo.com", "casa", "A", "8.8.8.8", 300)

        self.assertEqual(cliente.registros[1]["target"], "8.8.8.8")
        self.assertEqual(cliente.registros[2]["target"], "9.9.9.9")

    def test_varios_registros_iguales_se_detienen(self):
        cliente = FakeOvh(
            [
                {"id": 1, "fieldType": "A", "subDomain": "casa", "target": "1.1.1.1", "ttl": 300},
                {"id": 2, "fieldType": "A", "subDomain": "casa", "target": "8.8.4.4", "ttl": 300},
            ]
        )

        with self.assertRaises(script_ovh.UpdateError):
            script_ovh.upsert_registro(cliente, "ejemplo.com", "casa", "A", "8.8.8.8", 300)
        self.assertEqual(cliente.puts, [])

    def test_crea_si_no_existe(self):
        cliente = FakeOvh([])
        resultado = script_ovh.upsert_registro(cliente, "ejemplo.com", "casa", "A", "8.8.8.8", 300)
        self.assertEqual(resultado, "created")
        self.assertEqual(cliente.posts[0][1]["subDomain"], "casa")


class EstadoTests(unittest.TestCase):
    def test_salto_si_no_cambia(self):
        estado = {"last_ipv4": "8.8.8.8", "last_ipv6": "2001:db8::1"}
        self.assertTrue(script_ovh.ips_sin_cambio(estado, "8.8.8.8", "2001:db8::1", True))
        self.assertFalse(script_ovh.ips_sin_cambio(estado, "8.8.8.8", None, True))

    def test_guarda_de_forma_atomica(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "state.json")
            script_ovh.guardar_estado(ruta, {"last_ipv4": "8.8.8.8"})
            self.assertEqual(script_ovh.cargar_estado(ruta)["last_ipv4"], "8.8.8.8")


class IpPublicaTests(unittest.TestCase):
    @patch("script_ovh.requests.get")
    def test_usa_el_cuerpo_si_es_ip(self, get_mock):
        respuesta = Mock()
        respuesta.text = "8.8.8.8\n"
        get_mock.return_value = respuesta
        self.assertEqual(script_ovh.obtener_ip_publica("https://example.test", 4), "8.8.8.8")


if __name__ == "__main__":
    unittest.main()
