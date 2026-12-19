# EFRP — integración aislada (r1)

## Objetivo
Configurar Android Enterprise Factory Reset Protection (EFRP) para que, después de un restablecimiento de fábrica, solo las cuentas Google administrativas configuradas por CREDIXCEL puedan completar la activación del dispositivo.

El usuario final puede agregar y utilizar su Gmail personal durante el uso normal. Las cuentas personales no se incorporan a la allowlist EFRP.

## Cuenta administrativa de pruebas
La cuenta administrativa confirmada por el propietario del proyecto se mantiene fuera del repositorio y de los artefactos APK. Su identificador Google debe inyectarse desde configuración segura del backend de pruebas; no se debe publicar el correo ni el ID en código, workflow, logs, README ni APK.

## Contrato Android requerido
- Comprobar API Android 11/API 30 o superior.
- Comprobar que el agente de políticas del dispositivo soporta EFRP antes de intentar aplicarla.
- Requerir Device Owner y una política de aprovisionamiento compatible.
- Construir FactoryResetProtectionPolicy con la lista explícita de IDs administrativos y enabled=true.
- No confundir el ID de Google People API con correo electrónico ni con Android ID del dispositivo.
- No habilitar una lista vacía, no sustituirla por cuentas del cliente y no degradar silenciosamente si el OEM no soporta la política.
- Registrar resultado de soporte/aplicación sin exponer IDs ni correos.

## Backend y configuración
- La lista autorizada debe residir en configuración protegida del backend de pruebas.
- El servidor debe entregar al dispositivo solo los IDs aprobados mediante un canal autenticado y una respuesta vinculada al deviceId.
- Rechazar listas controladas por el cliente, respuestas sin firma/autenticación y cambios de cuenta fuera del flujo administrativo.
- No reutilizar claves de autorización de bloqueo/desbloqueo o de Factory Reset temporal.

## Límites y seguridad
- EFRP no evita el borrado físico mediante botones o recovery; controla qué cuentas pueden completar la configuración posterior cuando el dispositivo y el fabricante implementan EFRP.
- La compatibilidad real depende de Android, Device Owner, Google services y del OEM.
- No activar esta política en equipos de producción ni en el dispositivo de pruebas hasta validar soporte y el flujo de recuperación.
- Mantener la política fail-closed ante errores de red o configuración. No borrar la allowlist por timeout.
- Debe existir un procedimiento administrativo documentado para rotación/revocación de la cuenta autorizada.

## Criterios de aceptación antes de habilitar
1. El build Android compila con la API EFRP y valida el soporte en runtime.
2. El backend de pruebas entrega la lista autorizada desde configuración protegida.
3. Una cuenta Gmail personal sigue funcionando para uso normal antes del reset.
4. El flujo posterior al reset acepta la cuenta administrativa autorizada y no acepta una cuenta personal no autorizada.
5. Si el OEM no soporta EFRP, el sistema informa explícitamente «no compatible» y no presenta la protección como activa.
6. No se publica el ID/correo administrativo en el APK, Git, logs ni artefactos.
7. La prueba se realiza primero en un dispositivo de laboratorio que pueda recuperarse; no usar el Cloud Mobile activo como primer ensayo.

## Estado
Documento de especificación y criterios de aceptación. No constituye una implementación ni una confirmación de que EFRP esté activo. La integración de código Android/backend y la validación de compilación siguen pendientes.
