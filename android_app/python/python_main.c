/* python3 for XeFM Pocket: a CPython interpreter as a program of its own.
 *
 * The app's Python is Chaquopy's libpython3.13.so, loaded into the app's
 * process; Android ships no python program to run beside it. XeFM runs work
 * that keeps going in the background - a similar-files scan, a script in
 * PROGRAMS - as a process of its own, so it neither holds the app's GIL nor
 * dies with the app's UI. This is that program: the same libpython, started
 * the way CPython's own python is.
 *
 * It ships as libpython3exe.so in jniLibs (the one place an app may exec
 * from) and the launcher links it onto PATH as python3. Its standard library
 * and packages are the APK's, unpacked by the launcher into PYTHONHOME
 * (pocket_main.py, _python_runtime) on a thread of its own; a python started
 * before that is done waits for the directory to appear.
 */
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

#include <Python.h>

/* How long a python started during the first unpacking waits for it. */
#define WAIT_SECONDS 120

static int wait_for_home(void) {
    const char *home = getenv("PYTHONHOME");
    struct stat st;
    if (home == NULL || *home == '\0') {
        fprintf(stderr, "python3: PYTHONHOME is not set (start it from XeFM)\n");
        return 0;
    }
    for (int i = 0; i < WAIT_SECONDS * 10; i++) {
        if (stat(home, &st) == 0 && S_ISDIR(st.st_mode))
            return 1;
        usleep(100 * 1000);
    }
    fprintf(stderr, "python3: %s did not appear\n", home);
    return 0;
}

int main(int argc, char **argv) {
    if (!wait_for_home())
        return 1;
    return Py_BytesMain(argc, argv);
}
