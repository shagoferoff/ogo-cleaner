<?php
/**
 * Plugin Name: OGO Shield Security Log
 * Description: Local, opt-in audit events for WordPress accounts.
 * Requires PHP: 8.1
 */

namespace OGO\Shield\SecurityLog;

if (!defined('ABSPATH') || !defined('OGO_SHIELD_LOG_DIR') || !is_string(OGO_SHIELD_LOG_DIR)) {
    return;
}

const MAX_BYTES = 2 * 1024 * 1024;
const ARCHIVES = 4;

function is_inside(string $path, string $root): bool {
    $root = rtrim($root, DIRECTORY_SEPARATOR);
    return $path === $root || str_starts_with($path, $root . DIRECTORY_SEPARATOR);
}

function private_directory(): ?string {
    $path = OGO_SHIELD_LOG_DIR;
    if (!str_starts_with($path, '/') || is_link($path)) {
        return null;
    }

    $directory = @realpath($path);
    $wordpress = @realpath(ABSPATH);
    $document_root = !empty($_SERVER['DOCUMENT_ROOT']) ? @realpath($_SERVER['DOCUMENT_ROOT']) : false;
    $permissions = $directory !== false ? @fileperms($directory) : false;

    if ($directory === false || $wordpress === false || $permissions === false
        || !is_dir($directory) || ($permissions & 0777) !== 0700
        || is_inside($directory, $wordpress)
        || ($document_root !== false && is_inside($directory, $document_root))) {
        return null;
    }
    return $directory;
}

function safe_file(string $path): bool {
    clearstatcache(true, $path);
    if (is_link($path)) {
        return false;
    }
    if (!file_exists($path)) {
        return true;
    }
    $stat = @stat($path);
    return $stat !== false && is_file($path) && ($stat['mode'] & 0777) === 0600 && $stat['nlink'] === 1;
}

function open_file(string $path) {
    if (!safe_file($path)) {
        return false;
    }
    $previous = umask(0077);
    try {
        return @fopen($path, 'c+b');
    } finally {
        umask($previous);
    }
}

function rotate(string $path): bool {
    for ($index = ARCHIVES; $index >= 1; --$index) {
        $source = $index === 1 ? $path : $path . '.' . ($index - 1);
        $target = $path . '.' . $index;
        if (!safe_file($source) || !safe_file($target)
            || (is_file($source) && !@rename($source, $target))) {
            return false;
        }
    }
    return true;
}

function append_record(string $directory, string $line): bool {
    $lock = open_file($directory . '/events.lock');
    if ($lock === false) {
        return false;
    }
    $file = false;
    try {
        if (!@flock($lock, LOCK_EX | LOCK_NB)) {
            return false;
        }
        $path = $directory . '/events.jsonl';
        if (!safe_file($path)) {
            return false;
        }
        $size = is_file($path) ? @filesize($path) : 0;
        if ($size === false || ($size + strlen($line) + 1 > MAX_BYTES && !rotate($path))) {
            return false;
        }
        $file = open_file($path);
        if ($file === false || @fseek($file, 0, SEEK_END) !== 0) {
            return false;
        }
        $offset = @ftell($file);
        if ($offset === false) {
            return false;
        }
        // A worker killed during append can leave a partial line. Isolate it for the reader.
        if ($offset > 0 && @fseek($file, -1, SEEK_END) === 0 && @fread($file, 1) !== "\n") {
            $line = "\n" . $line;
        }
        if (@fwrite($file, $line) !== strlen($line) || !@fflush($file)) {
            @ftruncate($file, $offset);
            return false;
        }
        return true;
    } finally {
        if (is_resource($file)) {
            @fclose($file);
        }
        @fclose($lock);
    }
}

function record(string $event, int $subject = 0, ?int $actor = null): void {
    try {
        $directory = private_directory();
        if ($directory === null) {
            return;
        }
        $line = json_encode([
            'schema' => 1,
            'time_utc' => gmdate('Y-m-d\TH:i:s\Z'),
            'event' => $event,
            'site' => get_current_blog_id(),
            'subject' => $subject,
            'actor' => $actor ?? get_current_user_id(),
        ], JSON_THROW_ON_ERROR);
        append_record($directory, $line . "\n");
    } catch (\Throwable $error) {
        // Audit failures must never change an authentication decision.
    }
}

// Observe the final core cookie decision. The callback receives the decision and public numeric
// metadata only, and returns the unmodified decision. Do not record the earlier wp_login hook.
add_filter('send_auth_cookies', static function ($send, $expiry, $expiration, $user_id, $scheme) {
    if ($send && (int) $user_id > 0) {
        record('browser_session_issued', (int) $user_id, (int) $user_id);
    }
    return $send;
}, PHP_INT_MAX, 5);

add_action('wp_login_failed', static function (): void {
    record('password_authentication_failed', 0, 0);
}, 10, 0);
add_action('wp_logout', static function ($user_id): void {
    record('browser_logout', (int) $user_id, (int) $user_id);
});
add_action('application_password_did_authenticate', static function ($user): void {
    record('application_password_authentication', (int) $user->ID, (int) $user->ID);
}, 10, 1);
add_action('application_password_failed_authentication', static function (): void {
    record('application_password_authentication_failed', 0, 0);
}, 10, 0);
add_action('wp_create_application_password', static function ($user_id): void {
    record('application_password_created', (int) $user_id);
}, 10, 1);
add_action('wp_delete_application_password', static function ($user_id): void {
    record('application_password_revoked', (int) $user_id);
}, 10, 1);

foreach ([
    'user_register' => 'account_created',
    'deleted_user' => 'account_deleted',
] as $hook => $event) {
    add_action($hook, static function ($user_id) use ($event): void {
        record($event, (int) $user_id);
    }, 10, 1);
}

add_action('set_user_role', static function ($user_id, $role, $previous): void {
    $event = $role === 'administrator' ? 'administrator_granted' : 'role_changed';
    if ($role !== 'administrator' && in_array('administrator', $previous, true)) {
        $event = 'administrator_removed';
    }
    record($event, (int) $user_id);
}, 10, 3);
add_action('add_user_role', static function ($user_id, $role): void {
    record($role === 'administrator' ? 'administrator_granted' : 'role_added', (int) $user_id);
}, 10, 2);
add_action('remove_user_role', static function ($user_id, $role): void {
    record($role === 'administrator' ? 'administrator_removed' : 'role_removed', (int) $user_id);
}, 10, 2);

add_action('profile_update', static function ($user_id, $before): void {
    try {
        $after = get_userdata($user_id);
        if ($after && $before->user_email !== $after->user_email) {
            record('account_email_changed', (int) $user_id);
        }
        if ($after && $before->user_pass !== $after->user_pass) {
            record('account_password_changed', (int) $user_id);
        }
    } catch (\Throwable $error) {
        // Continue the underlying profile update.
    }
}, 10, 2);
add_action('after_password_reset', static function ($user): void {
    record('account_password_reset', (int) $user->ID);
}, 10, 1);
