<?php
if (!defined('ABSPATH')) exit;
require_once __DIR__.'/coverage-engine.php';

final class OGO_MC_Coverage {
    public static function init() {
        add_action('wp_ajax_ogo_mc_404',function(){ OGO_MC_Audit::ajax(true); });
        add_action('admin_post_ogo_mc_404_export',array(__CLASS__,'export'));
    }

    public static function upload($upload) {
        if (($upload['error']??UPLOAD_ERR_NO_FILE)!==UPLOAD_ERR_OK || !is_uploaded_file($upload['tmp_name']??'')) {
            throw new RuntimeException('Не вдалося завантажити файл. Виберіть ZIP або CSV із Search Console.');
        }
        return self::import_file($upload['tmp_name'],$upload['name']);
    }

    public static function import_file($file,$name) {
        $max=OGO_MC_Coverage_Engine::MAX_BYTES;
        if (filesize($file)>$max) throw new RuntimeException('Файл має бути до 2 МБ.');
        $extension=strtolower(pathinfo($name,PATHINFO_EXTENSION));
        $targets=null;
        if ($extension==='csv') {
            $stream=fopen($file,'rb');
            if (!$stream) throw new RuntimeException('Не вдалося прочитати CSV.');
            try { $targets=OGO_MC_Coverage_Engine::read_csv($stream); }
            finally { fclose($stream); }
        } elseif ($extension==='zip') {
            if (!class_exists('ZipArchive')) throw new RuntimeException('На сервері немає підтримки ZIP. Розпакуйте архів і завантажте CSV зі стовпцем URL.');
            $zip=new ZipArchive();
            if ($zip->open($file,ZipArchive::RDONLY)!==true) throw new RuntimeException('Не вдалося відкрити ZIP.');
            try {
                if ($zip->numFiles>20) throw new RuntimeException('У ZIP забагато файлів. Завантажте CSV зі стовпцем URL.');
                for ($index=0;$index<$zip->numFiles;++$index) {
                    $entry=$zip->statIndex($index);
                    if (!$entry || strtolower(pathinfo($entry['name'],PATHINFO_EXTENSION))!=='csv') continue;
                    if ($entry['size']>$max) throw new RuntimeException('Один із CSV в архіві перевищує 2 МБ.');
                    $data=$zip->getFromIndex($index,$max+1);
                    if ($data===false || strlen($data)>$max) throw new RuntimeException('Не вдалося прочитати CSV з архіву.');
                    $stream=fopen('php://memory','w+b');
                    try {
                        fwrite($stream,$data); rewind($stream);
                        $rows=OGO_MC_Coverage_Engine::read_csv($stream);
                    } finally { fclose($stream); }
                    if ($rows===null) continue;
                    if ($targets!==null) throw new RuntimeException('У ZIP кілька CSV зі стовпцем URL. Виберіть потрібний CSV окремо.');
                    $targets=$rows;
                }
            } finally { $zip->close(); }
        }
        if (!$targets) throw new RuntimeException('У файлі немає адрес у стовпці URL.');
        return $targets;
    }

    private static function url($args=array()) {
        return add_query_arg(array_merge(array('page'=>'ogo-media-cleaner','project'=>'coverage_404'),$args),admin_url('tools.php'));
    }

    private static function report_state($run) {
        if (!preg_match('/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/D',$run)) return array();
        return OGO_MC_Audit::state($run,true);
    }

    public static function targets($run) {
        $targets=get_option('ogo_mc_404_urls_'.$run,array());
        if (!$targets) throw new RuntimeException('Список імпортованих адрес цього запуску недоступний.');
        return $targets;
    }

    private static function report_rows($state) {
        $targets=self::targets($state['run']);
        $groups=OGO_MC_Audit::groups($state['run'],'coverage_404',count($targets));
        $index=array_column($groups,null,'group_key');
        $rows=array();
        foreach ($targets as $target) {
            $group=$index[$target['key']]??null;
            $target['materials']=(int)($group['materials']??0);
            $target['links']=(int)($group['links']??0);
            $target['status']=$target['key']===''?'invalid':($group?'found':'missing');
            $rows[]=array_merge($target,OGO_MC_Coverage_Engine::describe($target));
        }
        return $rows;
    }

    private static function patterns($rows) {
        $patterns=array();
        foreach ($rows as $row) {
            $id=hash('sha256',$row['pattern']);
            $patterns[$id][$row['raw']]=$row;
        }
        return $patterns;
    }

    private static function article_candidate($path) {
        if ($path==='') return null;
        $id=url_to_postid(home_url('/'.rawurlencode(ltrim($path,'/')).'/'));
        $post=$id?get_post($id):null;
        $canonical=$post?parse_url(get_permalink($post),PHP_URL_PATH):'';
        return $post && $post->post_type==='post' && $post->post_status==='publish' && !$post->post_password
            && rtrim(rawurldecode((string)$canonical),'/')===$path?$post:null;
    }

    private static function legacy_target($url) {
        require_once __DIR__.'/legacy.php';
        $parts=parse_url($url);
        if (array_key_exists('query',$parts) || array_key_exists('fragment',$parts)) return array('','Параметри або фрагмент адреси потребують перевірки.');
        $info=array('raw'=>$url,'parts'=>$parts);
        $review='';
        if (preg_match('~^/(woman|nashregion)/\d{4}-\d{2}-\d{2}/[1-9][0-9]*\.html/?$~iD',$parts['path'],$project)) {
            $info['parts']['path']=rtrim($parts['path'],'/');
            $result=$project[1]==='woman'?OGO_MC_Legacy::woman_replacement($info):OGO_MC_Legacy::nashregion_replacement($info);
            return self::legacy_project_target($result);
        }
        if (preg_match('~^/([a-z0-9-]+)/articles/(?:(?:view|toprint)/)?((\d{4}-\d{2}-\d{2})/[1-9][0-9]*\.html)/?$~iD',$parts['path'],$matched)) {
            $probe=$info;
            $probe['parts']['path']='/articles/view/'.$matched[2];
            list($id)=OGO_MC_Legacy::extract_id($probe);
            $original=$id?(string)get_post_meta($id,'old_url',true):'';
            $old=OGO_MC_Audit_Engine::resolve($original);
            if ($old && $old['host']==='ogo.ua' && $old['port']===null && rtrim($old['path'],'/')===rtrim($parts['path'],'/')) {
                $info=$probe;
            } else {
                $post=$id?get_post($id):null;
                if (!$post || substr($post->post_date,0,10)!==$matched[3]) return array('','Перевірити відповідник старого проєкту вручну.');
                $info=$probe;
                $review='ID і дата збігаються. Звірте статтю старого проєкту.';
            }
        }
        list($action,$result)=OGO_MC_Legacy::cleanup_decision($info);
        return $action==='replace'?array(html_entity_decode($result,ENT_QUOTES|ENT_HTML5,'UTF-8'),$review)
            :array('',$result?:'Відповідник за цим форматом потребує перевірки.');
    }

    private static function available_target($url) {
        if ($url==='https://ogo.ua/rubrics/view/consumer/') return true;
        if (!preg_match('~^https://ogo\.ua/tag/([a-z0-9_-]+)/$~D',$url,$m)) return false;
        $term=get_term_by('slug',$m[1],'post_tag');
        $link=$term?get_term_link($term):'';
        return is_string($link) && parse_url($link,PHP_URL_PATH)==='/tag/'.$m[1].'/';
    }

    private static function legacy_project_target($result) {
        return array($result[0]===null?'':html_entity_decode($result[0],ENT_QUOTES|ENT_HTML5,'UTF-8'),$result[1]??'');
    }

    private static function decision($row) {
        if ($row['kind']==='prefetch') { echo 'Залишити 404'; return; }
        if (in_array($row['kind'],array('technical','repair'),true)) {
            $candidate=self::article_candidate($row['candidate']);
            echo 'Перевірити адресу';
            if ($candidate) {
                $edit=get_edit_post_link($candidate->ID);
                echo '<br>Стаття-кандидат: ';
                if ($edit) echo '<a href="'.esc_url($edit).'">';
                echo esc_html(get_the_title($candidate)?:'Стаття '.$candidate->ID);
                if ($edit) echo '</a>';
            }
            return;
        }
        $target=self::available_target($row['destination'])?$row['destination']:''; $reason='';
        if ($row['kind']==='legacy') list($target,$reason)=self::legacy_target($row['url']);
        if ($target!=='') {
            echo 'Кандидат на 301<br><a href="'.esc_url($target).'">'.esc_html($target).'</a>';
            if ($reason!=='') echo '<br>'.esc_html($reason);
        } else echo esc_html($reason?:'Потрібно визначити рішення');
    }

    private static function label($status,$complete) {
        if ($status==='found') return 'Знайдено у матеріалах';
        if ($status==='invalid') return 'Адреса поза областю або пошкоджена';
        return $complete?'У матеріалах не знайдено':'Поки не знайдено';
    }

    private static function matches_filter($row,$filter) {
        if ($filter==='repair') return $row['kind']==='repair';
        if ($filter==='technical') return in_array($row['kind'],array('technical','prefetch','repair'),true);
        return !in_array($filter,array('found','missing','invalid'),true) || $row['status']===$filter;
    }

    public static function export() {
        if (!current_user_can('edit_others_posts')) wp_die('Недостатньо прав.','',array('response'=>403));
        $run=sanitize_text_field(wp_unslash($_GET['run']??''));
        check_admin_referer('ogo_mc_404_export_'.$run);
        $state=self::report_state($run);
        if (!$state || !OGO_MC_Audit::ready()) wp_die('Звіт недоступний.');
        $rows=self::report_rows($state);
        nocache_headers();
        header('Content-Type: text/csv; charset=UTF-8');
        header('Content-Disposition: attachment; filename="ogo-404-'.$run.'.csv"');
        $stream=fopen('php://output','w'); fwrite($stream,"\xEF\xBB\xBF");
        OGO_MC_Audit_Engine::csv_row($stream,array('url','google_last_crawl','status','materials','links','scan_complete','sources_report'));
        foreach ($rows as $row) {
            $sources=$row['materials']?self::url(array('run'=>$run,'group'=>$row['key'])):'';
            OGO_MC_Audit_Engine::csv_row($stream,array($row['raw'],$row['date'],self::label($row['status'],$state['complete']),$row['materials'],$row['links'],(int)$state['complete'],$sources));
        }
        fclose($stream);
        exit;
    }

    public static function page() {
        if (!current_user_can('edit_others_posts')) return;
        if (!OGO_MC_Audit::ready()) { echo '<div class="notice notice-error"><p>Таблиця ревізії недоступна.</p></div>'; return; }
        $current=OGO_MC_Audit::state('',true);
        $run=sanitize_text_field(wp_unslash($_GET['run']??($current['run']??'')));
        $state=self::report_state($run);
        $group=sanitize_key(wp_unslash($_GET['group']??''));
        if (!preg_match('/^[a-f0-9]{64}$/D',$group)) $group='';
        $filter=sanitize_key(wp_unslash($_GET['result']??''));
        $pattern=sanitize_key(wp_unslash($_GET['pattern']??''));
        $flat=($_GET['view']??'')==='urls';
        $page=max(1,absint($_GET['paged']??1));
        $limit=40; $rows=array(); $details=array(); $target=null; $more=false;
        $patterns=array(); $shown=array(); $visible=array(); $rule=null; $source_counts=array();
        try {
            if ($state) {
                $rows=self::report_rows($state);
                if ($group!=='') {
                    foreach ($rows as $row) if ($row['key']===$group) { $target=$row; break; }
                    if ($target) $details=OGO_MC_Audit::details($run,'coverage_404',$group,$limit+1,($page-1)*$limit);
                    $more=count($details)>$limit;
                } else {
                    $patterns=self::patterns($rows);
                    if ($pattern!=='' && !isset($patterns[$pattern])) $pattern='';
                    if ($pattern!=='') {
                        $rule=OGO_MC_Coverage_Engine::redirect_rule(array_values($patterns[$pattern]));
                        if ($rule && !self::available_target($rule['target'])) $rule=null;
                        $shown=array_values($patterns[$pattern]);
                    } elseif ($flat) $shown=$rows;
                    else {
                        $visible=array_filter($patterns,function($items) use ($filter){
                            foreach ($items as $item) if (self::matches_filter($item,$filter)) return true;
                            return false;
                        });
                        uasort($visible,function($a,$b){return count($b)<=>count($a) ?: strcmp(reset($a)['pattern'],reset($b)['pattern']);});
                        $more=count($visible)>$page*$limit;
                        $visible=array_slice($visible,($page-1)*$limit,$limit,true);
                        foreach ($visible as $id=>$items) {
                            $keys=array_unique(array_column(array_filter($items,function($row){return $row['materials']>0;}),'key'));
                            $source_counts[$id]=count($keys)>1?OGO_MC_Audit::coverage_materials($run,$keys):($keys?max(array_column($items,'materials')):0);
                        }
                    }
                }
            }
        } catch (Throwable $e) { echo '<div class="notice notice-error"><p>'.esc_html($e->getMessage()).'</p></div>'; return; }
        wp_enqueue_script('ogo-404',plugins_url('assets/audit.js',dirname(__DIR__).'/ogo-media-cleaner.php'),array(),OGO_Media_Cleaner::VERSION,true);
        wp_localize_script('ogo-404','ogoAudit',array('action'=>'ogo_mc_404','nonce'=>wp_create_nonce('ogo_mc_404'),'url'=>admin_url('admin-ajax.php'),'run'=>$current['run']??'','reportUrl'=>self::url()));
        $counts=array_count_values(array_column($rows,'status'));
        $filters=array(''=>'Усі адреси','found'=>'Є джерела у статтях','missing'=>'0 джерел','repair'=>'Некоректні URL для виправлення',
            'technical'=>'Усі некоректні й технічні URL','invalid'=>'Поза областю сканування');
        ?>
        <div class="wrap">
        <h1>OGO Cleaner — Не знайдено (404)</h1>
        <?php OGO_Media_Cleaner::navigation('coverage_404'); ?>
        <p>Завантажте ZIP із Search Console або CSV зі стовпцем URL. Ревізія шукає посилання в основному тексті опублікованих матеріалів WordPress. Дата в таблиці — останнє сканування Google.</p>
        <p>Звіт охоплює <code>post_content</code>. Меню, метаполя, шаблони, зовнішні сайти й поточний HTTP-статус залишаються поза цією перевіркою.</p>
        <p><label>Експорт Search Console <input type="file" id="ogo-audit-upload" accept=".zip,.csv"></label>
        <button class="button button-primary" id="ogo-audit-start">Почати ревізію</button>
        <button class="button" id="ogo-audit-scan" <?php disabled(empty($current['run']) || !empty($current['complete'])); ?>>Продовжити поточну ревізію</button>
        <button class="button" id="ogo-audit-stop">Зупинити після поточної порції</button></p>
        <p id="ogo-audit-progress" role="status" aria-live="polite"></p>
        <?php if ($state): ?>
        <form method="get">
        <input type="hidden" name="page" value="ogo-media-cleaner"><input type="hidden" name="project" value="coverage_404">
        <?php if ($pattern!==''): ?><input type="hidden" name="pattern" value="<?php echo esc_attr($pattern); ?>"><?php endif; ?>
        <?php if ($flat): ?><input type="hidden" name="view" value="urls"><?php endif; ?>
        <label>Запуск <select name="run"><?php foreach (get_option('ogo_mc_404_history',array()) as $id) {
            $report=self::report_state($id);
            if ($report) echo '<option value="'.esc_attr($id).'" '.selected($run,$id,false).'>'.esc_html($report['started'].' — '.($report['complete']?'завершено':'частково')).'</option>';
        } ?></select></label>
        <label>Результат <select name="result"><?php foreach ($filters as $key=>$label) echo '<option value="'.esc_attr($key).'" '.selected($filter,$key,false).'>'.esc_html($label).'</option>'; ?></select></label>
        <button class="button">Показати</button>
        </form>
        <p><?php echo $state['complete']?'Ревізію завершено.':'Частковий звіт. Сканування ще триває.'; ?> Перевірено матеріалів: <?php echo (int)$state['scanned']; ?>. Адрес у файлі: <?php echo count($rows); ?>. Зі збігами: <?php echo (int)($counts['found']??0); ?>.</p>
        <p>Кількість джерел показує, де адреса зустрічається в текстах статей. Рішення щодо 301 або 404 визначається окремо.</p>
        <p><a class="button" href="<?php echo esc_url(wp_nonce_url(add_query_arg(array('action'=>'ogo_mc_404_export','run'=>$run),admin_url('admin-post.php')),'ogo_mc_404_export_'.$run)); ?>">Завантажити CSV</a></p>
        <p>
        <a class="button" href="<?php echo esc_url(self::url(array('run'=>$run,'result'=>$filter))); ?>">Групи URL</a>
        <a class="button" href="<?php echo esc_url(self::url(array('run'=>$run,'view'=>'urls','result'=>$filter))); ?>">Список URL</a>
        <a class="button" href="<?php echo esc_url(self::url(array('run'=>$run,'view'=>'urls','result'=>'repair'))); ?>">Некоректні URL для виправлення</a>
        </p>
        <?php if ($group!==''): ?>
        <p><a href="<?php echo esc_url(self::url(array('run'=>$run,'result'=>$filter,'pattern'=>$pattern,'view'=>$flat?'urls':''))); ?>">← До списку адрес</a></p>
        <?php if ($target): ?><h2 style="overflow-wrap:anywhere"><?php echo esc_html($target['raw']); ?></h2><?php endif; ?>
        <table class="widefat striped"><thead><tr><th>Матеріал</th><th>Оригінальний href</th><th>Входжень</th></tr></thead><tbody>
        <?php foreach (array_slice($details,0,$limit) as $detail):
            $id=(int)$detail['post_id']; $edit=get_edit_post_link($id); ?>
        <tr><td><?php if ($edit): ?><a href="<?php echo esc_url($edit); ?>"><?php endif; ?><?php echo esc_html(get_the_title($id)?:'Матеріал '.$id); ?><?php if ($edit): ?></a><?php endif; ?></td>
        <td style="overflow-wrap:anywhere"><code><?php echo esc_html($detail['raw_url']); ?></code></td><td><?php echo (int)$detail['link_count']; ?></td></tr>
        <?php endforeach; ?>
        </tbody></table>
        <?php elseif ($pattern==='' && !$flat): ?>
        <table class="widefat striped"><thead><tr><th>Шаблон URL</th><th>Адрес</th><th>Приклади</th><th>Статей-джерел</th></tr></thead><tbody>
        <?php foreach ($visible as $id=>$items): $sample=reset($items); ?>
        <tr><td><a href="<?php echo esc_url(self::url(array('run'=>$run,'pattern'=>$id,'result'=>$filter))); ?>"><?php echo esc_html($sample['pattern']); ?></a></td>
        <td><?php echo count($items); ?></td><td style="overflow-wrap:anywhere"><?php foreach (array_slice($items,0,3) as $example) echo '<code>'.esc_html($example['raw']).'</code><br>'; ?></td>
        <td><?php echo (int)$source_counts[$id]; ?></td></tr>
        <?php endforeach; ?>
        </tbody></table>
        <?php if (!$visible): ?><p>За цим фільтром адрес немає.</p><?php endif; ?>
        <?php else:
            if ($pattern!=='') echo '<h2>'.esc_html(reset($patterns[$pattern])['pattern']).'</h2>';
            $shown=array_values(array_filter($shown,function($row) use ($filter){return self::matches_filter($row,$filter);}));
            usort($shown,function($a,$b){ return $b['materials']<=>$a['materials'] ?: strcmp($b['date'],$a['date']); });
            $more=count($shown)>$page*$limit;
        ?>
        <?php if ($rule): ?>
        <details><summary>Підготувати одне правило 301 для Redirection</summary>
        <p>Перенесіть наведені поля до Redirection. Виберіть Regex, точний збіг параметрів і код 301. Правило охоплює наведені шляхи з імпорту.</p>
        <p><label>URL джерела <textarea readonly rows="2" class="large-text code"><?php echo esc_textarea($rule['source']); ?></textarea></label></p>
        <p><label>URL цілі <input readonly class="large-text code" value="<?php echo esc_attr($rule['target']); ?>"></label></p>
        <p>Попередній перегляд · <?php echo count($rule['paths']); ?> шляхів → <?php echo esc_html($rule['target']); ?></p>
        <ul><?php foreach ($rule['paths'] as $path) echo '<li><code>'.esc_html($path).'</code></li>'; ?></ul>
        </details>
        <?php endif; ?>
        <table class="widefat striped"><thead><tr><th>URL із Search Console</th><th>Сканування Google</th><th>Збіги у статтях</th><th>Джерела</th><th>Посилань</th><th>Рішення щодо адреси</th></tr></thead><tbody>
        <?php foreach (array_slice($shown,($page-1)*$limit,$limit) as $row): ?>
        <tr><td style="overflow-wrap:anywhere"><?php if ($row['url']!==''): ?><a href="<?php echo esc_url($row['url']); ?>" target="_blank" rel="noopener noreferrer"><?php endif; ?><?php echo esc_html($row['raw']); ?><?php if ($row['url']!==''): ?></a><?php endif; ?></td>
        <td><?php echo esc_html($row['date']); ?></td><td><?php echo esc_html(self::label($row['status'],$state['complete'])); ?></td>
        <td><?php if ($row['materials']): ?><a href="<?php echo esc_url(self::url(array('run'=>$run,'group'=>$row['key'],'result'=>$filter,'pattern'=>$pattern,'view'=>$flat?'urls':''))); ?>"><?php echo (int)$row['materials']; ?> · Джерела</a><?php else: ?>0 джерел<?php endif; ?></td>
        <td><?php echo (int)$row['links']; ?></td><td><?php self::decision($row); ?></td></tr>
        <?php endforeach; ?>
        </tbody></table>
        <?php if (!$shown): ?><p>За цим фільтром адрес немає.</p><?php endif; ?>
        <?php endif; ?>
        <p><?php
        $args=array('run'=>$run,'group'=>$group,'result'=>$filter,'pattern'=>$pattern,'view'=>$flat?'urls':'');
        if ($page>1) echo '<a class="button" href="'.esc_url(self::url($args+array('paged'=>$page-1))).'">Назад</a> ';
        if ($more) echo '<a class="button" href="'.esc_url(self::url($args+array('paged'=>$page+1))).'">Далі</a>';
        ?></p>
        <?php endif; ?>
        </div>
        <?php
    }
}
