# Cierre Financiero

API GraphQL (FastAPI + Strawberry + SQLAlchemy + MySQL 8) con dashboard en HTML/CSS/JS vanilla y Chart.js. Series financieras diarias por cuenta, aislamiento por empresa, permisos consultados en BD en cada petición y creación de movimientos idempotente.

## Puesta en marcha

```bash
git clone <url-del-repositorio> cierre-financiero
cd cierre-financiero
cp .env.example .env        # Windows PowerShell: Copy-Item .env.example .env
docker compose up --build
```

> El archivo `.env` es opcional: `compose.yaml` define valores por defecto equivalentes.

- Dashboard: <http://localhost:8000>
- GraphiQL: <http://localhost:8000/graphql>

Al arrancar, la API reintenta la conexión a MySQL, crea las tablas (`Base.metadata.create_all`) y carga la semilla **solo si la base está vacía** (nunca duplica datos).

### Pruebas

Con la pila levantada, en otra terminal:

```bash
docker compose exec api pytest -v
```

(o `pip install -r requirements.txt && pytest` en local; usa `API_URL`, por defecto `http://localhost:8000/graphql`).

**Resultado esperado:** `8 passed`, 0 omitidas. Las mutaciones usan llaves `uuid4()` en la fecha 2026-12-01, por lo que pytest puede ejecutarse varias veces seguidas.

## Usuarios demo

Contraseña de todos: `Demo1234!` (datos de demostración, **no son secretos reales**).

| Correo | Empresa | Rol | Permisos |
|---|---|---|---|
| ana@empresa-a.test | A | Administrador | accounts.read, transactions.read, transactions.write |
| carlos@empresa-a.test | A | Consulta | accounts.read, transactions.read |
| beatriz@empresa-b.test | B | Administrador | accounts.read, transactions.read, transactions.write |

## Reglas principales

- Dinero: `DECIMAL(12,2)` en MySQL, `Decimal` en Python, `String` con 2 decimales en GraphQL.
- Errores exactos: `No autorizado`, `Permiso insuficiente`, `Cuenta no disponible`.
- Serie: saldo inicial = base + neto de movimientos activos con fecha < `fromDate`; rango inclusivo; los días sin movimientos aparecen en `0.00` conservando el saldo.

## Idempotencia por empresa (`company_id + idempotency_key`)

La unicidad es `UNIQUE(company_id, idempotency_key)` y no global por llave:

- Dos empresas pueden usar la misma llave (p. ej. un UUID generado por un cliente, o un valor predecible) sin colisionar ni interferir.
- Evita fugas entre empresas: una llave global permitiría deducir que otra empresa usó cierta llave (error distinto) o devolver el movimiento de otra empresa.
- Refleja el límite real de aislamiento del negocio: el tenant es la empresa.

La búsqueda y la inserción ocurren en la misma transacción; si dos peticiones concurrentes chocan con el índice único, se captura `IntegrityError`, se relee la fila ganadora y se aplica la misma comparación (mismos datos → mismo id; otros datos → error "otros datos").

## Diseño teórico: aviso en segundo plano de cuenta en números rojos (no implementado)

**Flujo.** Al confirmarse un movimiento que deja el saldo de una cuenta < 0, la API publica un evento `account.overdrawn` en una **cola de mensajes** (p. ej. RabbitMQ). Un **worker** consume el evento, lo enriquece (empresa, cuenta, saldo) y lo publica en un canal por empresa. El navegador abre una conexión **SSE** (`EventSource` a `/events`, autenticada con el JWT y filtrada por empresa y permiso `accounts.read`) y muestra la alerta sin recargar.

```
createTransaction ─► MySQL (movimiento + outbox) ─► relay ─► cola ─► worker ─► SSE ─► navegador
```

**Consumidor caído.**
- *Persistencia:* cola durable y mensajes persistentes; los eventos esperan hasta que el worker regrese.
- *Ack manual:* el worker confirma (`ack`) solo después de procesar; si muere antes, el broker reentrega.
- *Reintentos / DLQ:* reintentos con backoff exponencial y límite; al agotarse, el mensaje va a una *dead-letter queue* para inspección y reproceso manual, con alerta operativa.
- Si el navegador se desconecta, `EventSource` reconecta solo y envía `Last-Event-ID` para recuperar lo perdido.

**Deduplicación.**
- *Outbox:* el evento se inserta en una tabla `outbox` dentro de la misma transacción que el movimiento; un relay lo publica. Así no hay evento sin movimiento ni movimiento sin evento (entrega *at-least-once*).
- *`event_id` único:* cada evento lleva un UUID; el worker registra los ya procesados (índice único) y descarta repetidos, volviendo idempotente el procesamiento.
- *`Last-Event-ID`:* los eventos SSE usan ids monotónicos (`id:`); al reconectar, el servidor reenvía solo los posteriores y el cliente ignora ids ya vistos. Además se emite solo en la transición a negativo (no en cada movimiento mientras siga en rojo).

## Uso responsable de IA

- **En qué ayudó:** una asistente de IA generó el andamiaje inicial del código (modelos, esquema GraphQL, dashboard, pruebas, Docker) a partir de la especificación.
- **Qué se revisó/corrigió manualmente:** reglas de seguridad (orden de validaciones: token → permiso → cuenta; permisos leídos de MySQL y no del JWT; mensajes de error exactos sin filtrar datos de otras empresas), manejo de `Decimal` sin `float`, exclusión de movimientos inactivos, y la idempotencia ante concurrencia.
- **Cómo se verificó:** construyendo la pila con `docker compose up --build`, ejecutando `pytest` (8 pruebas, 0 omitidas, repetible), y comprobando manualmente en GraphiQL y en el dashboard los valores esperados de la semilla (p. ej. Banco 1200.00 → 1450.00). Todo el código debe ser revisado por una persona antes de usarse en producción.
