<?php

// Run with: php tests/security-log.php
$hooks = [];
$current = 12;
$directory = sys_get_temp_dir() . '/ogo-security-' . bin2hex(random_bytes(6));
mkdir($directory, 0700);
define('ABSPATH', __DIR__ . '/');
define('OGO_SHIELD_LOG_DIR', $directory);

function add_filter($hook, $callback, $priority = 10, $accepted = 1): void {
    $GLOBALS['hooks'][$hook][] = [$callback, $accepted];
}
function add_action($hook, $callback, $priority = 10, $accepted = 1): void {
    add_filter($hook, $callback, $priority, $accepted);
}
function get_current_blog_id(): int { return 1; }
function get_current_user_id(): int { return $GLOBALS['current']; }
function get_userdata($id): object {
    return (object) ['user_email' => 'test-after@example.invalid', 'user_pass' => 'test-hash-after'];
}
function fire(string $hook, ...$arguments) {
    $result = null;
    foreach ($GLOBALS['hooks'][$hook] as [$callback, $accepted]) {
        $result = $callback(...array_slice($arguments, 0, $accepted));
    }
    return $result;
}
function check($condition, string $message): void {
    if (!$condition) {
        throw new RuntimeException($message);
    }
}

require dirname(__DIR__) . '/wordpress/mu-plugins/ogo-shield-security-log.php';
check(isset($hooks['send_auth_cookies'], $hooks['wp_login_failed'], $hooks['profile_update']), 'Hooks registered');
check(!isset($hooks['wp_login']), 'No logging at the initial credential stage');
check(fire('send_auth_cookies', false, 0, 0, 12, 'auth', 'test-token') === false, 'Preserves suppression');
check(fire('send_auth_cookies', true, 0, 0, 12, 'auth', 'test-token') === true, 'Preserves issuance');
fire('wp_login_failed', 'test-login@example.invalid', new stdClass());
fire('set_user_role', 18, 'administrator', ['editor']);
fire('remove_user_role', 19, 'administrator');
fire('wp_create_application_password', 18, ['password' => 'test-api-secret']);
fire('application_password_did_authenticate', (object) ['ID' => 18], ['password' => 'test-api-secret']);
fire('profile_update', 18, (object) ['user_email' => 'test-before@example.invalid', 'user_pass' => 'test-hash-before']);

if (DIRECTORY_SEPARATOR === '\\') {
    check(!file_exists($directory . '/events.jsonl'), 'Deployment fails closed on Windows paths');
    rmdir($directory);
    echo "Hook checks passed; POSIX storage checks require Linux.\n";
    exit;
}

try {
    $path = $directory . '/events.jsonl';
    $data = file_get_contents($path);
    $events = array_map(static fn ($line) => json_decode($line, true, 512, JSON_THROW_ON_ERROR), file($path, FILE_IGNORE_NEW_LINES));
    check(array_column($events, 'event') === [
        'browser_session_issued', 'password_authentication_failed',
        'administrator_granted', 'administrator_removed', 'application_password_created',
        'application_password_authentication', 'account_email_changed', 'account_password_changed',
    ], 'Only expected event types');
    check(!str_contains($data, 'test-'), 'No credentials or personal strings');
    check(($events[0]['actor'] ?? 0) === 12 && ($events[2]['subject'] ?? 0) === 18, 'Expected IDs');
    check((fileperms($path) & 0777) === 0600, 'Private file');
    $lock = fopen($directory . '/events.lock', 'c+b');
    check(flock($lock, LOCK_EX | LOCK_NB), 'Acquire test lock');
    check(!\OGO\Shield\SecurityLog\append_record($directory, "{}\n"), 'Does not wait for lock');
    fclose($lock);
    file_put_contents($path, str_repeat('x', \OGO\Shield\SecurityLog\MAX_BYTES));
    check(\OGO\Shield\SecurityLog\append_record($directory, "{}\n"), 'Rotation permits append');
    check(is_file($path . '.1') && file_get_contents($path) === "{}\n", 'Rotates previous segment');
    file_put_contents($path, '{"incomplete":', FILE_APPEND);
    check(\OGO\Shield\SecurityLog\append_record($directory, "{}\n"), 'Accepts append after a partial row');
    check(str_ends_with(file_get_contents($path), "{\"incomplete\":\n{}\n"), 'Separates incomplete row');
    chmod($path, 0644);
    check(!\OGO\Shield\SecurityLog\append_record($directory, "{}\n"), 'Rejects permissive files');
    check(fire('send_auth_cookies', true, 0, 0, 12, 'auth') === true, 'Storage failure does not affect core');
    echo "Hook and POSIX storage checks passed.\n";
} finally {
    foreach (glob($directory . '/*') ?: [] as $temporary) {
        unlink($temporary);
    }
    rmdir($directory);
}
