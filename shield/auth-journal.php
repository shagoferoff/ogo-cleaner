<?php
/**
 * Plugin Name: OGO Shield — Auth Journal (draft)
 * Requires PHP: 8.1
 * Requires at least: 6.7
 */
namespace OGO\Shield\Journal;

defined('ABSPATH') || exit;

// Local POSIX storage, provisioned by the operator outside all served paths.
function storage(): ?string {
    if (!defined('OGO_SHIELD_LOG_DIR') || DIRECTORY_SEPARATOR !== '/') {
        return null;
    }
    $dir = realpath(OGO_SHIELD_LOG_DIR);
    if (!$dir || $dir !== OGO_SHIELD_LOG_DIR || !is_dir($dir) ||
        (fileperms($dir) & 0777) !== 0700) {
        return null;
    }
    foreach ([ABSPATH, $_SERVER['DOCUMENT_ROOT'] ?? ''] as $root) {
        if (!$root || !($real = realpath($root)) ||
            str_starts_with($dir . '/', rtrim($real, '/') . '/')) {
            return null;
        }
    }
    return $dir;
}

function private_file(string $path) {
    if (is_link($path)) {
        return false;
    }
    $new = !file_exists($path);
    if (!$new && !is_file($path)) {
        return false;
    }
    $f = fopen($path, $new ? 'x+b' : 'r+b');
    if (!$f) {
        return false;
    }
    if ($new) {
        chmod($path, 0600);
    }
    $stat = fstat($f);
    if (!$stat || $stat['nlink'] !== 1 || ($stat['mode'] & 0170777) !== 0100600) {
        fclose($f);
        return false;
    }
    return $f;
}

// Fixed ring: current file plus three generations. Never wait for another request.
function append_event(string $dir, string $line, int $limit = 1048576): bool {
    $base = $dir . '/auth.jsonl';
    $lock = private_file($base . '.lock');
    if (!$lock) {
        return false;
    }
    $file = null;
    try {
        if (!flock($lock, LOCK_EX | LOCK_NB) || strlen($line) > $limit) {
            return false;
        }
        clearstatcache();
        $file = private_file($base);
        if (!$file || fseek($file, 0, SEEK_END) !== 0) {
            return false;
        }
        $offset = ftell($file);
        if ($offset === false) {
            return false;
        }
        if ($offset + strlen($line) > $limit) {
            fclose($file);
            $file = null;
            for ($i = 3; $i > 0; --$i) {
                $src = $i === 1 ? $base : $base . '.' . ($i - 1);
                $dst = $base . '.' . $i;
                if (is_link($src) || is_link($dst) ||
                    (file_exists($src) && (!is_file($src) || !rename($src, $dst)))) {
                    return false;
                }
            }
            $file = private_file($base);
            if (!$file) {
                return false;
            }
            $offset = 0;
        }
        if (fwrite($file, $line) !== strlen($line) || !fflush($file)) {
            ftruncate($file, $offset);
            return false;
        }
        return true;
    } finally {
        if (is_resource($file)) {
            fclose($file);
        }
        fclose($lock);
    }
}

const EVENTS = [
    'login.ok', 'login.failed', 'logout', 'account.created', 'account.deleted',
    'role.set', 'role.add', 'role.remove', 'email.changed', 'password.changed',
    'app.created', 'app.updated', 'app.deleted', 'app.ok', 'app.failed',
];

function record(string $event, int $subject = 0): void {
    static $busy = false;
    if ($busy || !in_array($event, EVENTS, true)) {
        return;
    }
    $busy = true;
    try {
        $dir = @storage();
        if (!$dir) {
            return;
        }
        // Never resolve the current user here: authentication may still be in progress.
        $actor = (int) ($GLOBALS['current_user']->ID ?? 0);
        $line = json_encode([
            'v' => 1, 'utc' => gmdate('Y-m-d\TH:i:s\Z'), 'event' => $event,
            'actor' => $actor, 'subject' => $subject,
        ], JSON_THROW_ON_ERROR) . "\n";
        @append_event($dir, $line);
    } catch (\Throwable $ignored) {
        // A log failure must not change the outcome of authentication.
    } finally {
        $busy = false;
    }
}

foreach ([
    'wp_logout' => 'logout', 'user_register' => 'account.created',
    'deleted_user' => 'account.deleted', 'set_user_role' => 'role.set',
    'add_user_role' => 'role.add', 'remove_user_role' => 'role.remove',
    'wp_create_application_password' => 'app.created',
    'wp_update_application_password' => 'app.updated',
    'wp_delete_application_password' => 'app.deleted',
] as $hook => $event) {
    add_action($hook, static fn($id) => record($event, (int) $id), 10, 1);
}
add_action('wp_login_failed', static fn() => record('login.failed'), 10, 0);
add_action('application_password_failed_authentication', static fn() => record('app.failed'), 10, 0);
add_action('application_password_did_authenticate', static fn($user) => record('app.ok', (int) $user->ID), 10, 1);
add_action('wp_login', static fn($_, $user) => record('login.ok', (int) $user->ID), 10, 2);
add_action('wp_set_password', static fn($_, $id) => record('password.changed', (int) $id), 10, 2);
add_action('profile_update', static function ($id, $old) {
    try {
        $user = get_userdata($id);
        if ($user && $user->user_email !== $old->user_email) {
            record('email.changed', (int) $id);
        }
        if ($user && $user->user_pass !== $old->user_pass) {
            record('password.changed', (int) $id);
        }
    } catch (\Throwable $ignored) {
        return;
    }
}, 10, 2);
