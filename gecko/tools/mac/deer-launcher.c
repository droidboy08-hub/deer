/*
 * Native macOS launcher for Deer.app (CFBundleExecutable).
 *
 * Points Gecko at Contents/Resources/browser/application.ini via XUL_APP_FILE so
 * Gecko's user app-data root is ~/Library/Application Support/Deer/ instead of
 * ~/Library/Application Support/Firefox/ (which macOS TCC blocks third-party
 * apps from reading). Ensures ~/Library/Application Support/Deer/Profile exists
 * with the `vitre-profile` marker required by config.js, sets XRE_PROFILE_PATH,
 * and execs Contents/MacOS/firefox in-place with argv[0] ending in
 * /Contents/MacOS/firefox (required by nsMacUtilsImpl::GetAppPath).
 */
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <pwd.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int mkdir_p(const char *path, mode_t mode) {
  char tmp[PATH_MAX];
  size_t len = strlen(path);
  if (len == 0 || len >= sizeof(tmp)) return -1;
  memcpy(tmp, path, len + 1);
  for (char *p = tmp + 1; *p; p++) {
    if (*p == '/') {
      *p = '\0';
      if (mkdir(tmp, mode) != 0 && errno != EEXIST) return -1;
      *p = '/';
    }
  }
  if (mkdir(tmp, mode) != 0 && errno != EEXIST) return -1;
  return 0;
}

static int has_marker(const char *dir) {
  if (!dir || !*dir) return 0;
  char marker[PATH_MAX];
  int n = snprintf(marker, sizeof(marker), "%s/vitre-profile", dir);
  if (n < 0 || (size_t)n >= sizeof(marker)) return 0;
  struct stat st;
  return stat(marker, &st) == 0 && S_ISREG(st.st_mode);
}

int main(int argc, char **argv) {
  uint32_t raw_len = 0;
  _NSGetExecutablePath(NULL, &raw_len);
  char *raw = (char *)malloc(raw_len + 1);
  if (!raw || _NSGetExecutablePath(raw, &raw_len) != 0) {
    fprintf(stderr, "Deer: failed to locate executable path\n");
    return 3;
  }

  char exe_real[PATH_MAX];
  if (!realpath(raw, exe_real)) {
    fprintf(stderr, "Deer: failed to resolve executable path\n");
    return 3;
  }
  free(raw);

  char *slash = strrchr(exe_real, '/');
  if (!slash) {
    fprintf(stderr, "Deer: unexpected executable path %s\n", exe_real);
    return 3;
  }
  *slash = '\0'; /* .../Contents/MacOS */

  char firefox_path[PATH_MAX];
  int fn = snprintf(firefox_path, sizeof(firefox_path), "%s/firefox", exe_real);
  if (fn < 0 || (size_t)fn >= sizeof(firefox_path)) {
    fprintf(stderr, "Deer: engine path too long\n");
    return 3;
  }

  char contents_dir[PATH_MAX];
  snprintf(contents_dir, sizeof(contents_dir), "%s", exe_real);
  char *macos_slash = strrchr(contents_dir, '/');
  if (!macos_slash) {
    fprintf(stderr, "Deer: unexpected Contents path %s\n", contents_dir);
    return 3;
  }
  *macos_slash = '\0'; /* .../Contents */

  char app_ini[PATH_MAX];
  int an = snprintf(app_ini, sizeof(app_ini), "%s/Resources/browser/application.ini", contents_dir);
  if (an < 0 || (size_t)an >= sizeof(app_ini)) {
    fprintf(stderr, "Deer: application.ini path too long\n");
    return 3;
  }

  const char *existing_env = getenv("XRE_PROFILE_PATH");
  if (!has_marker(existing_env)) {
    const char *home = getenv("HOME");
    if (!home || !*home) {
      struct passwd *pw = getpwuid(getuid());
      if (pw) home = pw->pw_dir;
    }
    if (!home || !*home) {
      fprintf(stderr, "Deer: HOME is not set\n");
      return 3;
    }

    char profile[PATH_MAX];
    int pn = snprintf(profile, sizeof(profile), "%s/Library/Application Support/Deer/Profile", home);
    if (pn < 0 || (size_t)pn >= sizeof(profile)) {
      fprintf(stderr, "Deer: profile path too long\n");
      return 3;
    }
    if (mkdir_p(profile, 0755) != 0) {
      fprintf(stderr, "Deer: failed to create profile directory %s: %s\n", profile, strerror(errno));
      return 3;
    }

    char marker[PATH_MAX];
    int mn = snprintf(marker, sizeof(marker), "%s/vitre-profile", profile);
    if (mn < 0 || (size_t)mn >= sizeof(marker)) {
      fprintf(stderr, "Deer: marker path too long\n");
      return 3;
    }
    int fd = open(marker, O_CREAT | O_WRONLY, 0644);
    if (fd < 0) {
      fprintf(stderr, "Deer: failed to create profile marker %s: %s\n", marker, strerror(errno));
      return 3;
    }
    close(fd);
    setenv("XRE_PROFILE_PATH", profile, 1);
  }

  struct stat ini_st;
  if (stat(app_ini, &ini_st) == 0 && S_ISREG(ini_st.st_mode)) {
    setenv("XUL_APP_FILE", app_ini, 1);
  } else {
    unsetenv("XUL_APP_FILE");
  }
  unsetenv("XRE_PROFILE_LOCAL_PATH");
  unsetenv("MOZ_NEW_INSTANCE");
  setenv("MOZ_CRASHREPORTER_DISABLE", "1", 1);

  char **child_argv = (char **)calloc((size_t)argc + 1, sizeof(char *));
  if (!child_argv) return 3;
  child_argv[0] = firefox_path;
  for (int i = 1; i < argc; i++) {
    child_argv[i] = argv[i];
  }
  child_argv[argc] = NULL;

  execv(firefox_path, child_argv);
  fprintf(stderr, "Deer: execv(%s) failed: %s\n", firefox_path, strerror(errno));
  return 2;
}
