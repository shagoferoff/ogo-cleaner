<?php
namespace OGO\Shield\Journal;
if (PHP_SAPI !== 'cli') exit;

function check($ok, $case) {
    if (!$ok) throw new \RuntimeException($case);
}
function add_action($hook, $callback, $priority, $count) {
    $GLOBALS['hooks'][$hook] = [$callback, $count];
}
function fire($hook, ...$args) {
    [$callback, $n] = $GLOBALS['hooks'][$hook];
    $callback(...array_slice($args, 0, $n));
}
function get_userdata($id) {
    return (object) ['user_email' => 'new', 'user_pass' => 'new'];
}

// Model POSIX permission bits on Windows only. The file I/O and locks are real.
if (PHP_OS_FAMILY === 'Windows') {
    define(__NAMESPACE__ . '\\DIRECTORY_SEPARATOR', '/');
    function fileperms($path) { return 0700; }
    function fstat($f) {
        $stat = \fstat($f);
        $stat['mode'] = 0100600;
        $stat['nlink'] = 1;
        return $stat;
    }
}
$tmp = sys_get_temp_dir() . '/shield-' . bin2hex(random_bytes(10));
check(mkdir($tmp, 0700), 'temp');
define('OGO_SHIELD_LOG_DIR', realpath($tmp));
define('ABSPATH', __DIR__);
$_SERVER['DOCUMENT_ROOT'] = realpath($tmp);
require dirname(__DIR__) . '/shield/auth-journal.php';
$base = $tmp . '/auth.jsonl';
try {
    fire('wp_login_failed', 'SECRET');
    check(!file_exists($base), 'deny webroot');
    $_SERVER['DOCUMENT_ROOT'] = __DIR__;
    $current_user = (object) ['ID' => 11, 'user_pass' => 'SECRET'];
    $_COOKIE['auth'] = 'SECRET';
    fire('wp_login', 'SECRET', $current_user);
    fire('wp_login_failed', 'SECRET', 'SECRET');
    fire('wp_set_password', 'SECRET', 18);
    fire('profile_update', 18, (object) ['user_pass'=>'SECRET','user_email'=>'SECRET']);
    fire('wp_create_application_password', 18, ['key'=>'SECRET'], 'SECRET');
    fire('application_password_did_authenticate', $current_user, ['key'=>'SECRET']);
    fire('set_user_role', 18, 'SECRET');
    fire('wp_delete_application_password', 18, 'SECRET');
    fire('wp_logout', 11);
    record('SECRET');
    $raw = file_get_contents($base);
    check(!str_contains($raw, 'SECRET'), 'redaction');
    $events = array_map(fn($s) => json_decode($s, true, 32, JSON_THROW_ON_ERROR), file($base));
    check(array_column($events, 'event') === [
        'login.ok','login.failed','password.changed','email.changed','password.changed',
        'app.created','app.ok','role.set','app.deleted','logout',
    ], 'events');
    foreach ($events as $row) check(array_keys($row) === ['v','utc','event','actor','subject'], 'schema');
    check($events[1]['subject'] === 0 && $events[2]['subject'] === 18, 'ids');
    $lock = fopen($base . '.lock', 'r+b');
    check(flock($lock, LOCK_EX), 'lock');
    fire('wp_login_failed');
    fclose($lock);
    check(file_get_contents($base) === $raw, 'busy');
    for ($i = 0; $i < 10; $i++) check(append_event($tmp, "$i\n", 2), 'rotate');
    check(file_get_contents($base . '.3') === "6\n" && !file_exists($base . '.4'), 'ring');
    if (PHP_OS_FAMILY !== 'Windows') {
        chmod($tmp, 0755);
        clearstatcache();
        check(storage() === null, 'unsafe mode');
        chmod($tmp, 0700);
        unlink($base);
        symlink($base . '.1', $base);
        check(!append_event($tmp, "x\n"), 'symlink');
    }
    echo "OK ", PHP_OS_FAMILY, "\n";
} finally {
    foreach (glob($base . '*') as $path) unlink($path);
    rmdir($tmp);
}
