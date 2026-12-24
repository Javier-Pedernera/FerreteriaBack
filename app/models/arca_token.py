from datetime import datetime, timezone
from app import db


class ArcaToken(db.Model):
    __tablename__ = 'arca_tokens'

    id = db.Column(db.Integer, primary_key=True)

    # Servicio de ARCA para el que se pidió este ticket (ej. "wsfe",
    # "ws_sr_padron_a13"). Cada servicio requiere su propio TA, no se
    # puede reusar el de otro aunque el certificado sea el mismo.
    service = db.Column(db.String(50), nullable=False, server_default="wsfe")

    token = db.Column(db.Text, nullable=False)
    sign = db.Column(db.Text, nullable=False)

    expiration_time = db.Column(db.DateTime, nullable=False)

    fecha_creacion = db.Column(
        db.DateTime,
        default=lambda: datetime.now(timezone.utc)
    )

    def is_valid(self):
        if not self.expiration_time:
            return False

        now = datetime.now(timezone.utc)

        # Si expiration_time viene sin tz, lo convertimos
        if self.expiration_time.tzinfo is None:
            expiration = self.expiration_time.replace(tzinfo=timezone.utc)
        else:
            expiration = self.expiration_time

        return expiration > now

    def __repr__(self):
        return f'<ArcaToken vence={self.expiration_time}>'