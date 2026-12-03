<?php
/** Match imported Search Console URLs against links in published material. */
final class OGO_MC_Coverage_Engine {
    public const MAX_BYTES = 2097152;
    private const MAX_ROWS = 5000;

    private static function resolve($url,$base='https://ogo.ua/') {
        // Browsers strip embedded tabs and line breaks and encode literal spaces.
        $url=str_replace(array("\t","\r","\n"),'',trim($url));
        $url=preg_replace_callback('/[^\x21-\x7E]|["<>\x60]/',function($m){return rawurlencode($m[0]);},$url);
        $url=preg_replace_callback('/%([a-f0-9]{2})/i',function($m){
            $byte=chr(hexdec($m[1]));
            return preg_match('/^[A-Za-z0-9._~-]$/D',$byte)?$byte:strtoupper($m[0]);
        },$url);
        $parts=OGO_MC_Audit_Engine::resolve(htmlspecialchars($url,ENT_QUOTES | ENT_HTML5,'UTF-8'),$base);
        if (!$parts || $parts['host']!=='ogo.ua' || $parts['port']!==null) return null;
        $path=$parts['path'].(array_key_exists('query',$parts)?'?'.$parts['query']:'');
        return array('key'=>hash('sha256',$path),'url'=>$parts['url']);
    }

    public static function read_csv($stream) {
        $header=fgetcsv($stream,0,',','"','');
        if (!$header || strcasecmp(ltrim(trim((string)$header[0]),"\xEF\xBB\xBF"),'URL')!==0) return null;
        $targets=array();
        while (($row=fgetcsv($stream,0,',','"',''))!==false) {
            $url=trim((string)$row[0]);
            if ($url==='') continue;
            if (count($targets)>=self::MAX_ROWS) throw new RuntimeException('У файлі понад 5 000 рядків. Розділіть список на кілька CSV.');
            // Treat the export as data. An unsupported URL still gets a report row.
            if (preg_match('//u',$url)!==1) throw new RuntimeException('Збережіть CSV у кодуванні UTF-8.');
            $url_parts=preg_match('~^https?://~i',$url)?self::resolve($url):null;
            $date=trim((string)($row[1]??''));
            $targets[]=array('raw'=>$url,'date'=>preg_match('/^\d{4}-\d{2}-\d{2}$/D',$date)?$date:'','key'=>$url_parts['key']??'','url'=>$url_parts['url']??'');
        }
        return $targets;
    }

    public static function describe($row) {
        $parts=parse_url($row['url']?:$row['raw'])?:array();
        $path=$parts['path']??'';
        $decoded=rawurldecode($path);
        $description=array('pattern'=>'Інші адреси','kind'=>'other','candidate'=>'','destination'=>'');
        if ($row['key']!=='' && !isset($parts['query']) && preg_match('~^/(?:\*|wp-\*(?:\.php)?|wp-content(?:/(?:plugins|uploads|themes(?:/[a-z0-9-]+)?))?/\*)/?$~Di',$decoded)) {
            return array_replace($description,array('pattern'=>'Некоректні й технічні URL','kind'=>'prefetch'));
        }
        $broken='(?:mailto\s*:|https?\s*:?//?|(?:w{2,3}\.)?ogo\.(?:rv\.)?ua/)';
        if ($row['key']!=='' && preg_match('~^(/[\p{L}\p{N}_-]+)/+(.+)$~usD',$decoded,$m)
            && (preg_match('~(?:'.$broken.'|\([a-z0-9.-]+\.[a-z]{2,}/|[\p{Z}\x00-\x20«»“”"<>])~iu',$m[2])
                && !preg_match('~^(?:/articles|/rubrics|/archive|/wp-[^/]+)$~iD',$m[1]))) {
            return array_replace($description,array('pattern'=>'Некоректні й технічні URL','kind'=>'repair','candidate'=>$m[1]));
        }
        if ($row['key']==='' || preg_match('~(?:'.$broken.'|[\x00-\x1f<>*])~i',$decoded)
            || preg_match('~^/(?:wp-(?:content|includes|admin)(?:/|$)|wp-[^/]*\.php$|xmlrpc\.php$)~i',$path)) {
            return array_replace($description,array('pattern'=>'Некоректні й технічні URL','kind'=>'technical'));
        }
        if (preg_match('~^((?:/[a-z0-9-]+)?/articles(?:/(?:view|toprint))?)/(?:([0-9]{4}-[0-9-]+)/)?[1-9][0-9]*(\.html?|html)?/?$~iD',$path,$m)) {
            $suffix=($m[2]??'')!==''?'/РРРР-ММ-ДД':'';
            return array_replace($description,array('pattern'=>$m[1].$suffix.'/ID'.($m[3]??''),'kind'=>'legacy'));
        }
        if (preg_match('~^((?:/[a-z0-9-]+)?/articles(?:/(?:view|toprint))?)(?:/|$)~i',$path,$m)) {
            return array_replace($description,array('pattern'=>$m[1].'/…','kind'=>'legacy'));
        }
        if (preg_match('~^/(woman|nashregion)/\d{4}-\d{2}-\d{2}/[1-9][0-9]*\.html/?$~iD',$path,$m)) {
            return array_replace($description,array('pattern'=>'/'.$m[1].'/РРРР-ММ-ДД/ID.html','kind'=>'legacy'));
        }
        if (preg_match('~^/grip/novunu/[0-9]+/?$~D',$path)) {
            return array_replace($description,array('pattern'=>'/grip/novunu/номер','kind'=>'archive'));
        }
        if (preg_match('~^/archive/\d{4}-\d{2}-\d{2}/[^/]+/[0-9]+/?$~D',$path)) {
            return array_replace($description,array('pattern'=>'/archive/РРРР-ММ-ДД/розділ/ID','kind'=>'archive'));
        }
        if (preg_match('~^/rubrics/[^/]+/\d{4}-\d{2}-\d{2}/[0-9]+/?$~D',$path)) {
            return array_replace($description,array('pattern'=>'/rubrics/рубрика/РРРР-ММ-ДД/ID','kind'=>'archive'));
        }
        if (preg_match('~^((?:/[a-z0-9-]+)?/rubrics/view/[a-z0-9_-]+)(?:/page[:/][0-9]+)?/?$~D',$path,$m)) {
            $description['pattern']=$m[1].' · сторінки рубрики';
            if (!array_key_exists('query',$parts) && !array_key_exists('fragment',$parts)
            ) {
                if ($m[1]==='/rubrics/view/ogoloshennya') $description['destination']='https://ogo.ua/rubrics/view/consumer/';
                else {
                    require_once __DIR__.'/editorial.php';
                    $description['destination']=OGO_MC_Editorial::destination_for_path($m[1])??'';
                }
            }
        } elseif (preg_match('~^(/[^/]+)/[^/]~',$path,$m)) {
            $description['pattern']=$m[1].'/…';
        }
        return $description;
    }

    public static function redirect_rule($rows) {
        $target=$rows[0]['destination']??'';
        if ($target==='') return null;
        $paths=array();
        foreach ($rows as $row) {
            if ($row['destination']!==$target) return null;
            $parts=parse_url($row['url']);
            $path=$parts['path']??'';
            if ($path==='' || strncmp($path,'//',2)===0 || $path===parse_url($target,PHP_URL_PATH)
                || array_key_exists('query',$parts) || array_key_exists('fragment',$parts)) return null;
            $paths[$path]=true;
        }
        $patterns=array_map(function($path){return preg_quote($path,'@');},array_keys($paths));
        $source=count($patterns)===1?'^'.$patterns[0].'$':'^(?:'.implode('|',$patterns).')$';
        if (strlen($source)>4000) return null;
        return array('source'=>$source,'target'=>$target,'paths'=>array_keys($paths));
    }

    public static function extract($content,$base,$keys) {
        // On a local copy, resolve relative links against the original site path.
        $base_parts=parse_url($base);
        $site_host=strtolower($base_parts['host']??'');
        $base=preg_replace('~^https?://[^/?#]+~i','https://ogo.ua',$base);
        $rows=array();
        foreach (OGO_MC_Engine::html_tokens($content) as list($tag)) {
            if (!preg_match('~^<a(?=[\s/>])~i',$tag)) continue;
            $href=OGO_MC_Engine::href_info($tag);
            if (!$href) continue;
            $url=html_entity_decode($href['raw'],ENT_QUOTES | ENT_HTML5,'UTF-8');
            $parts=$href['parts'];
            if ($site_host!=='' && !in_array($site_host,array('ogo.ua','www.ogo.ua'),true)
                && strtolower($parts['host']??'')===$site_host && ($parts['port']??null)===($base_parts['port']??null)
                && !isset($parts['user']) && !isset($parts['pass'])) {
                $url=preg_replace('~^(?:https?:)?//[^/?#]+~i','https://ogo.ua',trim($url));
            }
            $target=self::resolve($url,$base);
            if (!$target || !isset($keys[$target['key']])) continue;
            $variant=hash('sha256',$href['raw']);
            if (isset($rows[$variant])) {
                ++$rows[$variant]['link_count'];
                continue;
            }
            $rows[$variant]=array(
                'group_key'=>$target['key'],'variant_key'=>$variant,'group_url'=>$target['url'],
                'category'=>'coverage_404','target_url'=>'','suggestion'=>'',
                'raw_url'=>$href['raw'],'resolved_url'=>$target['url'],'link_count'=>1,
            );
        }
        return array_values($rows);
    }
}
