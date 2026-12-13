# Configurar Meta (Instagram + Facebook)

Camino actual: **token de Página** obtenido con el workflow `meta-setup` (README, sección 3b). No caduca, pero el acceso a datos se renueva cada ~90 días. El camino de abajo, con **usuario del sistema**, queda como alternativa si el portfolio comercial te deja crear usuarios del sistema (en ese caso cargá `META_SYSTEM_USER_TOKEN` y dejá vacío `META_ACCESS_TOKEN`).

1. **Cuenta de Instagram profesional** (Empresa o Creador) **vinculada a tu Página de Facebook**
   (Instagram → Configuración → Cuenta → Cambiar a cuenta profesional; luego vincular la Página).
2. **Business Manager** (business.facebook.com): la Página y la cuenta de IG tienen que estar dentro.
3. **App de Meta** (developers.facebook.com → Mis apps → Crear app → tipo *Empresa*), asociada al mismo Business Manager.
   Agregá los productos *Instagram* (API con inicio de sesión de Facebook) y *Facebook Login for Business*.
4. **Usuario del sistema:** Business Manager → Configuración del negocio → Usuarios → Usuarios del sistema →
   Agregar (rol Administrador). Asignale activos: la **Página** (control total), la **cuenta de Instagram** y la **app**.
5. **Generar token** del usuario del sistema, app = tu app, caducidad = *Nunca* (o 60 días), con permisos:
   `instagram_basic`, `instagram_content_publish`, `pages_read_engagement`, `pages_manage_posts`,
   `pages_show_list`, `business_management`. Guardalo como secreto `META_SYSTEM_USER_TOKEN`.
6. **IDs:**
   - `FB_PAGE_ID`: Página → Información (o `GET /me/accounts` con el token).
   - `IG_USER_ID`: `GET https://graph.facebook.com/v24.0/{FB_PAGE_ID}?fields=instagram_business_account&access_token=...`
     → `instagram_business_account.id`.
7. Si la Página pide **Autorización de publicación de la Página** (Page Publishing Authorization), completala o no se podrá publicar.
8. Probá con `DRY_RUN=false` y `PUBLISH_TARGETS=ig` una vez (Actions → bot → Run workflow, `dry_run` destildado,
   `force_task: historia`).

El mantenimiento diario verifica el token (`/debug_token`): avisa si es inválido, si faltan permisos o si vence en menos de 10 días.
