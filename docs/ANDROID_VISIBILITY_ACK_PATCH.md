# Parche Android: visibilidad del icono y confirmación de órdenes

Este parche corresponde al código Android extraído del artefacto de revisión 1.4.8 (no es un proyecto Android completo).

## Aplicación

Desde la raíz del proyecto Android que contiene `main/AndroidManifest.xml` y `main/java/...`, aplicar:

```bash
patch -p1 < patches/credixcel-1.4.8-visibility-ack.patch
```

## Cambios

- La actividad `MainActivity` deja de ser el componente con categoría `LAUNCHER`.
- Se crea `LauncherAlias`, independiente del alias `ManagedHomeAlias`.
- Las órdenes `HIDE_APP` y `SHOW_APP` mantienen `MainActivity` habilitada y solo cambian `LauncherAlias`; no desactivan la actividad destino ni el alias HOME.
- Los ACK autenticados se reintentan hasta tres veces con pausas de 1 y 2 segundos. El servidor acepta ACK final idéntico de forma idempotente.

## Límite de validación

El archivo fuente de revisión no contiene el proyecto Gradle completo. El parche está preparado sobre los archivos inspeccionados y el manifiesto fue validado como XML, pero todavía requiere aplicarse al proyecto Android completo y compilarse en GitHub Actions antes de producir o instalar una APK. No instalarlo en el Xiaomi sin esa validación.
