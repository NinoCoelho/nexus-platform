# Copyright © 2026 Idemir Dias Coelho.
# Licensed under the Nexus Community License 1.0.
# See LICENSE for details.
# Commercial use requires a separate license.

"""Gateway de TESTE para os testes de integração do satélite.

Sobe o app real do servidor numa porta livre, com diretório de dados
temporário, um usuário descartável e um device. NUNCA toca o gateway do dono
(porta 18900) nem seus dados. Protocolo com o teste:

  stdout: uma linha JSON {"port": N, "device_token": "...", "instance_token": "inst-tok"}
  stdin : "revoke\n" revoga o device; EOF encerra o servidor.

Env: NEXUS_PLATFORM_SATELLITE_MIN_VERSION (opcional) passa direto ao servidor.
"""
import asyncio
import json
import secrets
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import uvicorn

SERVER = Path(__file__).resolve().parents[4] / "server"
sys.path.insert(0, str(SERVER / "tests"))
sys.path.insert(0, str(SERVER / "src"))

from conftest import make_config  # noqa: E402
from nexus_platform_server.app import create_app  # noqa: E402
from nexus_platform_server.security import sha256_hex  # noqa: E402


async def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="sat-gw-"))
    app = create_app(
        make_config(
            tmp / "platform",
            sweep_secs=9999,
            bridge_tools=["terminal", "terminal_job", "filesystem", "browser", "site_credentials"],
        )
    )
    auth = app.state.platform.auth
    user = auth.create_user(f"sat-{secrets.token_hex(4)}@teste.invalid", secrets.token_urlsafe(18), role="user", plan_id=None)
    uid = str(user["id"])
    # Pareamento como no produto: código curto de uso único (o app o troca pelo token do dispositivo).
    import datetime as _dt

    raw_code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
    app.state.platform.store.create_pairing_code(
        sha256_hex(raw_code), uid, "satellite",
        (_dt.datetime.now(_dt.UTC) + _dt.timedelta(minutes=10)).isoformat(),
    )
    device_token = f"{raw_code[:4]}-{raw_code[4:]}"  # o que o teste passa ao app como código
    app.state.platform.supervisor._workers[uid] = SimpleNamespace(
        token="inst-tok", user_id=uid, proc=SimpleNamespace(poll=lambda: None)
    )
    from nexus_platform_server.security import fernet_for  # noqa: E402

    app.state.platform.store.upsert_site_credential(
        cred_id="cred-it",
        user_id=uid,
        domain="127.0.0.1",
        username="fulano@teste",
        password_enc=fernet_for(auth._secret).encrypt(b"S3nha-Integr@cao").decode("utf-8"),
    )
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    port = server.servers[0].sockets[0].getsockname()[1]
    print(json.dumps({"port": port, "device_token": device_token, "instance_token": "inst-tok"}), flush=True)

    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    while True:
        line = await reader.readline()
        if not line:
            break
        if line.strip() == b"revoke":
            for d in app.state.platform.store.list_devices(uid):
                app.state.platform.store.revoke_device(d["device_id"])
    server.should_exit = True
    await task


asyncio.run(main())
