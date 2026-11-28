# Despliegue en el VPS (Ubuntu + Docker Compose)

Servidor: `barberiacali.com` · IP `178.219.0.83`.

Arquitectura: **Nginx** (frontend compilado + proxy) → **Gunicorn/Django** → **PostgreSQL 16**, más un servicio que envía los recordatorios cada hora.

## 0. Antes de empezar (en tu computador)

1. Hacer commit y push de los dos repositorios con los cambios de producción:
   - backend: `https://github.com/jhonatanestiven00/barbershop`
   - frontend: `https://github.com/jhonatanestiven00/barbershop_front`
2. En el panel del proveedor, comprobar que el **DNS** de `barberiacali.com` (registro A) apunta a `178.219.0.83`. Sin esto solo funciona por IP.

## 1. Entrar al servidor y asegurarlo

```bash
ssh root@178.219.0.83
adduser barberia                 # usuario normal
usermod -aG sudo barberia
ufw allow OpenSSH && ufw allow 80 && ufw allow 443 && ufw enable
```

Después entra como ese usuario: `ssh barberia@178.219.0.83`.

Con poca RAM (1 GB), agregar memoria de intercambio:

```bash
sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

## 2. Instalar Docker

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER      # cerrar sesión y volver a entrar
docker compose version
```

## 3. Descargar el código (dos repositorios, uno junto al otro)

```bash
sudo mkdir -p /opt/barberia && sudo chown $USER /opt/barberia && cd /opt/barberia
git clone https://github.com/jhonatanestiven00/barbershop.git
git clone https://github.com/jhonatanestiven00/barbershop_front.git barbershop-app
```

## 4. Configurar

```bash
cd /opt/barberia/barbershop
cp .env.production.example .env.prod
nano .env.prod
```

Cambiar como mínimo: `SECRET_KEY` (generar una nueva), `POSTGRES_PASSWORD` y la misma clave dentro de `DATABASE_URL`, y, si se usan, `GROQ_API_KEY` y las credenciales de correo. Con IP o dominio ya vienen los valores de `ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS` y `CSRF_TRUSTED_ORIGINS`.

```bash
cp ../barbershop-app/nginx/default.conf ../barbershop-app/nginx/active.conf
```

## 5. Levantar

```bash
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml ps
docker compose -f docker-compose.prod.yml logs -f web
```

El servicio `web` aplica las migraciones al arrancar. La primera compilación tarda varios minutos.

## 6. Datos iniciales

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py createsuperuser
```

Entrar a `http://barberiacali.com/admin/` (o `http://178.219.0.83/admin/`) y crear categorías, servicios, barberos (con su rol) y horarios.

## 7. HTTPS (solo con dominio apuntando al servidor)

1. Emitir el certificado:

```bash
docker compose -f docker-compose.prod.yml --profile tools run --rm certbot certonly \
  --webroot -w /var/www/certbot \
  -d barberiacali.com -d www.barberiacali.com \
  --email TU_CORREO --agree-tos --no-eff-email
```

2. Activar la configuración HTTPS:

```bash
cp ../barbershop-app/nginx/https.conf ../barbershop-app/nginx/active.conf
```

3. En `.env.prod`: cambiar `USE_HTTPS=True` y los orígenes de `CORS_ALLOWED_ORIGINS` y `CSRF_TRUSTED_ORIGINS` a `https://...`.
4. Reiniciar: `docker compose -f docker-compose.prod.yml up -d` y `docker compose -f docker-compose.prod.yml restart nginx`.
5. Renovación (cada ~60 días): `docker compose -f docker-compose.prod.yml --profile tools run --rm certbot renew && docker compose -f docker-compose.prod.yml restart nginx`.

## 8. Verificación

- La pantalla de inicio carga y el catálogo de servicios se muestra.
- Se puede registrar, iniciar sesión y agendar una cita.
- `/api/docs/` responde y `/admin/` solo deja entrar a administradores.
- Llega el correo de confirmación (si se configuró SMTP) o aparece en `logs web`.
- `docker compose -f docker-compose.prod.yml logs reminders` muestra la ejecución horaria.

## 9. Actualizar la aplicación

```bash
cd /opt/barberia/barbershop && git pull
cd ../barbershop-app && git pull
cd ../barbershop
docker compose -f docker-compose.prod.yml up -d --build
```

## 10. Copia de seguridad

```bash
docker compose -f docker-compose.prod.yml exec -T db pg_dump -U barberia barbershop > respaldo_$(date +%F).sql
```
