# Integración EFRP del servidor

Esta integración agrega `POST /api/device/efrp/config` al backend CREDIXCEL.

## Configuración requerida en Render

En el servicio de backend que vaya a recibir esta versión, configurar la variable protegida:

- `EFRP_ALLOWED_ACCOUNT_IDS`: lista separada por comas de los identificadores numéricos de las cuentas administrativas autorizadas para Android FRP.

Reglas aplicadas por el endpoint:
- Entre 1 y 10 identificadores.
- Cada identificador debe contener entre 10 y 30 dígitos.
- No se incluyen identificadores en los registros de auditoría.
- La respuesta usa `Cache-Control: no-store`.
- La ruta valida el par `deviceId/deviceToken`, enrolamiento completo, Device Owner confirmado y coincidencia exacta de `androidId`. Todas las respuestas de esta ruta usan `Cache-Control: no-store`.

**Límite de confianza:** `device_owner_confirmed` se establece durante `/api/device/enrollment/complete` a partir de las comprobaciones comunicadas por la app Android (`deviceOwner=true` y `adminActive=true`). El servidor valida el token enrolado y conserva esa confirmación, pero no puede inspeccionar directamente el estado Device Owner del sistema operativo. La confirmación Android debe proceder de una comprobación local real mediante `DevicePolicyManager`; no debe tratarse como una atestación criptográfica independiente.

No guardar valores reales de cuentas en el repositorio, APK, documentación ni logs. Configurar el valor únicamente como variable protegida del servicio Render.

## Prueba segura

Después de integrar y desplegar en un entorno autorizado:
1. Confirmar `/health`.
2. Ejecutar sincronización desde un dispositivo enrolado.
3. Verificar respuesta EFRP y evento `DEVICE_EFRP_CONFIG_DELIVERED`.
4. Confirmar en Android que la política fue aceptada y leída de vuelta.

Una respuesta HTTP 200 del endpoint solo confirma entrega de configuración; no demuestra por sí sola que el OEM/Google FRP agent haya aplicado la política. No probar mediante factory reset en un dispositivo de producción.
