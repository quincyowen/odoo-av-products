/* LD_PRELOAD shim for wkhtmltopdf on old kernels (Synology 3.10: no getrandom()).
 * glibc >= 2.36 arc4random() aborts with "cannot get entropy for arc4random" there;
 * these replacements read /dev/urandom instead. Only loaded for the wkhtmltopdf subprocess. */
#include <stdint.h>
#include <stddef.h>
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>

static void fill(void *buf, size_t n) {
    unsigned char *p = buf;
    int fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
    while (fd >= 0 && n) {
        ssize_t r = read(fd, p, n);
        if (r < 0) { if (errno == EINTR) continue; break; }
        p += r; n -= (size_t)r;
    }
    if (fd >= 0) close(fd);
    for (; n; n--) *p++ = (unsigned char)(n * 2654435761u);  /* never reached on a sane system */
}
uint32_t arc4random(void) { uint32_t v; fill(&v, sizeof v); return v; }
void arc4random_buf(void *buf, size_t n) { fill(buf, n); }
uint32_t arc4random_uniform(uint32_t upper) {
    if (upper < 2) return 0;
    uint32_t min = -upper % upper, r;
    do { r = arc4random(); } while (r < min);
    return r % upper;
}
