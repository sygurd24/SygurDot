/*
 * Native Linux PAM module for hardened local IR facial verification (pam_face_auth.so).
 *
 * Supported PAM options (passed in /etc/pam.d/<service>):
 * - (default, e.g. i3lock):
 *     Calls pam_get_authtok(). Non-empty password returns PAM_IGNORE (<0.05ms) so
 *     pam_unix validates it without touching the IR camera. Empty Enter triggers
 *     VERIFY <user> against /run/face-auth/face-auth.sock.
 * - auto (e.g. LightDM first auth line):
 *     Scans immediately on greeter load without prompting for a password.
 *     Retries briefly on cold boot while face-auth.service finishes loading ONNX.
 *     Returns PAM_SUCCESS on live IR match, or PAM_IGNORE on failure/unenrolled/disabled
 *     so PAM falls back seamlessly to pam_unix password prompt.
 * - empty_retry (e.g. LightDM fallback line after pam_unix):
 *     Inspects existing PAM_AUTHTOK via pam_get_item() without prompting again.
 *     If the user submitted an empty Enter at the password box, triggers IR face scan;
 *     if a non-empty password was typed, returns PAM_IGNORE immediately (<0.05ms).
 * - unlock_keyring (LightDM only, honored strictly when geteuid() == 0):
 *     Sends VERIFY_KEYRING <user>. Upon live IR match, if the daemon unseals the
 *     TPM2-bound login.keyring secret, sets PAM_AUTHTOK for pam_gnome_keyring.so
 *     and scrubs all stack copies with explicit_bzero().
 */

#ifndef _DEFAULT_SOURCE
#define _DEFAULT_SOURCE
#endif
#define PAM_SM_AUTH

#include <errno.h>
#include <security/pam_ext.h>
#include <security/pam_modules.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>

#define SYSTEM_SOCK_DIR  "/run/face-auth"
#define SYSTEM_SOCK_PATH "/run/face-auth/face-auth.sock"
#define MAX_USERNAME_LEN 64
#define STARTUP_RETRY_MAX 25
#define STARTUP_RETRY_US  100000 /* 100 ms -> up to 2.5s on cold boot */

static int is_valid_username(const char *u) {
    if (u == NULL || u[0] == '\0') {
        return 0;
    }
    size_t len = 0;
    for (size_t i = 0; u[i] != '\0'; i++) {
        unsigned char c = (unsigned char)u[i];
        if (i >= MAX_USERNAME_LEN) {
            return 0;
        }
        int ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_';
        if (i > 0) {
            ok = ok || c == '.' || c == '-';
        }
        if (!ok) {
            return 0;
        }
        if (i > 0 && u[i] == '.' && u[i - 1] == '.') {
            return 0;
        }
        len = i + 1;
    }
    return len > 0;
}

static int b64_val(unsigned char c) {
    if (c >= 'A' && c <= 'Z') return (int)(c - 'A');
    if (c >= 'a' && c <= 'z') return (int)(c - 'a' + 26);
    if (c >= '0' && c <= '9') return (int)(c - '0' + 52);
    if (c == '+') return 62;
    if (c == '/') return 63;
    return -1;
}

static ssize_t b64_decode(const char *in, size_t in_len, char *out, size_t out_cap) {
    while (in_len > 0 && (in[in_len - 1] == '\n' || in[in_len - 1] == '\r' || in[in_len - 1] == ' ')) {
        in_len--;
    }
    if (in_len == 0 || (in_len % 4) != 0) {
        return -1;
    }

    size_t pos = 0;
    for (size_t i = 0; i < in_len; i += 4) {
        unsigned char c0 = (unsigned char)in[i];
        unsigned char c1 = (unsigned char)in[i + 1];
        unsigned char c2 = (unsigned char)in[i + 2];
        unsigned char c3 = (unsigned char)in[i + 3];

        int v0 = b64_val(c0);
        int v1 = b64_val(c1);
        if (v0 < 0 || v1 < 0) {
            return -1;
        }

        int pad2 = (c2 == '=');
        int pad3 = (c3 == '=');
        if (pad2 && !pad3) {
            return -1;
        }
        if ((pad2 || pad3) && (i + 4 != in_len)) {
            return -1;
        }

        int v2 = pad2 ? 0 : b64_val(c2);
        int v3 = pad3 ? 0 : b64_val(c3);
        if (v2 < 0 || v3 < 0) {
            return -1;
        }

        unsigned int triple = ((unsigned int)v0 << 18) | ((unsigned int)v1 << 12) |
                              ((unsigned int)v2 << 6) | (unsigned int)v3;

        if (pos + 1 >= out_cap) return -1;
        out[pos++] = (char)((triple >> 16) & 0xFF);
        if (!pad2) {
            if (pos + 1 >= out_cap) return -1;
            out[pos++] = (char)((triple >> 8) & 0xFF);
        }
        if (!pad3) {
            if (pos + 1 >= out_cap) return -1;
            out[pos++] = (char)(triple & 0xFF);
        }
    }
    out[pos] = '\0';
    return (ssize_t)pos;
}

static int check_sock_dir_root_owned(int *was_enoent) {
    struct stat st;
    if (was_enoent != NULL) {
        *was_enoent = 0;
    }
    if (lstat(SYSTEM_SOCK_DIR, &st) != 0) {
        if (was_enoent != NULL && errno == ENOENT) {
            *was_enoent = 1;
        }
        return 0;
    }
    if (!S_ISDIR(st.st_mode) || st.st_uid != 0 || (st.st_mode & 0022) != 0) {
        return 0;
    }
    return 1;
}

static int connect_daemon(int wait_for_startup) {
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    strncpy(addr.sun_path, SYSTEM_SOCK_PATH, sizeof(addr.sun_path) - 1);

    int max_attempts = wait_for_startup ? STARTUP_RETRY_MAX : 1;
    for (int attempt = 0; attempt < max_attempts; attempt++) {
        int was_enoent = 0;
        if (!check_sock_dir_root_owned(&was_enoent)) {
            if (wait_for_startup && was_enoent && attempt + 1 < max_attempts) {
                usleep(STARTUP_RETRY_US);
                continue;
            }
            return -1;
        }

        int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
        if (fd < 0) {
            return -1;
        }

        struct timeval tv;
        tv.tv_sec = 12;
        tv.tv_usec = 0;
        setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

        if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) == 0) {
            return fd;
        }

        int err = errno;
        close(fd);
        if (!wait_for_startup || (err != ENOENT && err != ECONNREFUSED && err != EAGAIN)) {
            return -1;
        }
        usleep(STARTUP_RETRY_US);
    }
    return -1;
}

static int write_all(int fd, const char *buf, size_t len) {
    size_t sent = 0;
    while (sent < len) {
        /* MSG_NOSIGNAL prevents SIGPIPE from terminating i3lock (fail-open bypass) */
        ssize_t n = send(fd, buf + sent, len - sent, MSG_NOSIGNAL);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (n == 0) {
            return -1;
        }
        sent += (size_t)n;
    }
    return 0;
}

static ssize_t read_line(int fd, char *buf, size_t cap) {
    size_t total = 0;
    while (total + 1 < cap) {
        ssize_t n = read(fd, buf + total, cap - 1 - total);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (n == 0) {
            break;
        }
        total += (size_t)n;
        if (memchr(buf, '\n', total) != NULL) {
            break;
        }
    }
    buf[total] = '\0';
    return (ssize_t)total;
}

static int query_face_daemon(
    pam_handle_t *pamh,
    const char *user,
    int want_keyring,
    int wait_for_startup,
    int soft_fail
) {
    if (!is_valid_username(user)) {
        return PAM_IGNORE;
    }

    int fd = connect_daemon(wait_for_startup);
    if (fd < 0) {
        return PAM_IGNORE;
    }

    int use_keyring = (want_keyring && geteuid() == 0);
    char req[128];
    int req_len = snprintf(
        req,
        sizeof(req),
        "%s %s\n",
        use_keyring ? "VERIFY_KEYRING" : "VERIFY",
        user
    );
    if (req_len <= 0 || (size_t)req_len >= sizeof(req)) {
        close(fd);
        return PAM_IGNORE;
    }

    if (write_all(fd, req, (size_t)req_len) != 0) {
        close(fd);
        return PAM_IGNORE;
    }

    char resp[1024];
    ssize_t r = read_line(fd, resp, sizeof(resp));
    close(fd);
    if (r <= 0) {
        explicit_bzero(resp, sizeof(resp));
        return PAM_IGNORE;
    }

    int result = soft_fail ? PAM_IGNORE : PAM_AUTH_ERR;

    if (use_keyring && strncmp(resp, "OK_KEYRING ", 11) == 0) {
        char secret[768];
        ssize_t slen = b64_decode(resp + 11, (size_t)(r - 11), secret, sizeof(secret));
        if (slen > 0) {
            /* Provide unsealed login.keyring secret to downstream pam_gnome_keyring.so */
            (void)pam_set_item(pamh, PAM_AUTHTOK, secret);
        }
        explicit_bzero(secret, sizeof(secret));
        result = PAM_SUCCESS;
    } else if (strncmp(resp, "OK", 2) == 0 && (resp[2] == ' ' || resp[2] == '\n' || resp[2] == '\0')) {
        result = PAM_SUCCESS;
    } else if (strncmp(resp, "FAIL disabled", 13) == 0 || strncmp(resp, "FAIL not_enrolled", 17) == 0) {
        result = PAM_IGNORE;
    }

    explicit_bzero(resp, sizeof(resp));
    return result;
}

PAM_EXTERN int pam_sm_authenticate(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)flags;

    int mode_auto = 0;
    int mode_empty_retry = 0;
    int want_keyring = 0;

    for (int i = 0; i < argc; i++) {
        if (argv[i] == NULL) continue;
        if (strcmp(argv[i], "auto") == 0) {
            mode_auto = 1;
        } else if (strcmp(argv[i], "empty_retry") == 0) {
            mode_empty_retry = 1;
        } else if (strcmp(argv[i], "unlock_keyring") == 0) {
            want_keyring = 1;
        }
    }

    const char *user = NULL;
    if (pam_get_user(pamh, &user, NULL) != PAM_SUCCESS || !is_valid_username(user)) {
        return PAM_IGNORE;
    }

    if (mode_auto) {
        return query_face_daemon(pamh, user, want_keyring, /*wait_for_startup=*/1, /*soft_fail=*/1);
    }

    if (mode_empty_retry) {
        const void *item = NULL;
        if (pam_get_item(pamh, PAM_AUTHTOK, &item) != PAM_SUCCESS || item == NULL) {
            return PAM_IGNORE;
        }
        const char *authtok = (const char *)item;
        if (authtok[0] != '\0') {
            return PAM_IGNORE;
        }
        return query_face_daemon(pamh, user, want_keyring, /*wait_for_startup=*/0, /*soft_fail=*/0);
    }

    /* Default mode (i3lock): prompt/retrieve buffer, scan only on empty Enter */
    const char *authtok = NULL;
    int rc = pam_get_authtok(pamh, PAM_AUTHTOK, &authtok, NULL);
    if (rc != PAM_SUCCESS) {
        return PAM_IGNORE;
    }

    /* Non-empty password -> skip IR scan and let pam_unix verify it */
    if (authtok != NULL && authtok[0] != '\0') {
        return PAM_IGNORE;
    }

    return query_face_daemon(pamh, user, /*want_keyring=*/0, /*wait_for_startup=*/0, /*soft_fail=*/0);
}

PAM_EXTERN int pam_sm_setcred(pam_handle_t *pamh, int flags, int argc, const char **argv) {
    (void)pamh;
    (void)flags;
    (void)argc;
    (void)argv;
    return PAM_SUCCESS;
}
