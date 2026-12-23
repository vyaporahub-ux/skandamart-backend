import ssl

import truststore
from django.core.mail.backends.smtp import EmailBackend
from django.utils.functional import cached_property


class SystemTrustEmailBackend(EmailBackend):
    """
    Checks the mail server's certificate against the computer's own list of trusted ones.
    Python on a Mac comes with a separate list that is often empty, so every mail server would be refused.
    """

    @cached_property
    def ssl_context(self):
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
