<?php
/**
 * Plugin Name: RankScope Connector
 * Description: Lets your private RankScope app apply SEO fixes (titles, meta descriptions, schema) and ping IndexNow. Works with or without Yoast, Rank Math or SEOPress.
 * Version: 1.1.0
 * Author: RankScope
 * License: GPLv2 or later
 */
if (!defined('ABSPATH')) exit;

const RANKSCOPE_VER = '1.1.0';

function rankscope_seo_plugin() {
	if (defined('WPSEO_VERSION')) return 'yoast';
	if (class_exists('RankMath')) return 'rankmath';
	if (defined('SEOPRESS_VERSION')) return 'seopress';
	if (defined('AIOSEO_VERSION')) return 'aioseo';
	return '';
}

function rankscope_indexnow_key() {
	$k = get_option('rankscope_indexnow_key');
	if (!$k) { $k = wp_generate_password(32, false, false); update_option('rankscope_indexnow_key', $k); }
	return $k;
}

/* Current SEO values: ours first, then the active SEO plugin's own fields. */
function rankscope_get($id, $field) {
	$own = get_post_meta($id, '_rankscope_' . $field, true);
	if ($own !== '') return $own;
	$map = array(
		'title' => array('_yoast_wpseo_title', 'rank_math_title', '_seopress_titles_title'),
		'description' => array('_yoast_wpseo_metadesc', 'rank_math_description', '_seopress_titles_desc'),
	);
	foreach (isset($map[$field]) ? $map[$field] : array() as $k) {
		$v = get_post_meta($id, $k, true);
		if ($v !== '') return $v;
	}
	return '';
}

add_action('rest_api_init', function () {
	register_rest_route('rankscope/v1', '/info', array(
		'methods' => 'GET',
		'permission_callback' => function () { return current_user_can('edit_pages'); },
		'callback' => function () {
			return array('version' => RANKSCOPE_VER, 'front_page' => (int) get_option('page_on_front'), 'seo_plugin' => rankscope_seo_plugin(),
				'indexnow_key' => rankscope_indexnow_key(), 'llms' => get_option('rankscope_llms', ''), 'home' => array('title' => get_option('rankscope_home_title', ''),
				'description' => get_option('rankscope_home_description', ''), 'schema' => get_option('rankscope_home_schema', '')));
		},
	));
	register_rest_route('rankscope/v1', '/seo/(?P<id>\d+)', array(
		'methods' => 'POST',
		'permission_callback' => function ($r) { return current_user_can('edit_post', (int) $r['id']); },
		'callback' => function ($r) {
			$id = (int) $r['id'];
			foreach (array('title', 'description', 'schema') as $f) {
				if ($r->has_param($f)) {
					$v = $f === 'schema' ? (string) $r[$f] : sanitize_text_field($r[$f]);
					if ($v === '') delete_post_meta($id, '_rankscope_' . $f); else update_post_meta($id, '_rankscope_' . $f, wp_slash($v));
				}
			}
			clean_post_cache($id);
			return array('ok' => true);
		},
	));
	register_rest_route('rankscope/v1', '/llms', array(
		'methods' => 'POST',
		'permission_callback' => function () { return current_user_can('manage_options'); },
		'callback' => function ($r) { update_option('rankscope_llms', (string) $r['text']); return array('ok' => true); },
	));
	register_rest_route('rankscope/v1', '/home', array(
		'methods' => 'POST',
		'permission_callback' => function () { return current_user_can('manage_options'); },
		'callback' => function ($r) {
			foreach (array('title', 'description', 'schema') as $f) {
				if ($r->has_param($f)) update_option('rankscope_home_' . $f, $f === 'schema' ? (string) $r[$f] : sanitize_text_field($r[$f]));
			}
			return array('ok' => true);
		},
	));
	foreach (array('post', 'page', 'product') as $type) {
		register_rest_field($type, 'rankscope', array('get_callback' => function ($o) {
			return array('seo_title' => rankscope_get($o['id'], 'title'), 'seo_description' => rankscope_get($o['id'], 'description'),
				'schema' => get_post_meta($o['id'], '_rankscope_schema', true), 'seo_plugin' => rankscope_seo_plugin());
		}));
	}
});

/* Values to show on the current page. */
function rankscope_current($field) {
	if (is_front_page() && !get_option('page_on_front')) return get_option('rankscope_home_' . $field, '');
	if (is_singular()) return get_post_meta(get_queried_object_id(), '_rankscope_' . $field, true);
	return '';
}

/* Titles & descriptions: override the SEO plugin's output, or add them if no SEO plugin is active. */
add_filter('pre_get_document_title', function ($t) { $v = rankscope_current('title'); return $v !== '' ? $v : $t; }, 99);
add_filter('wpseo_title', function ($t) { $v = rankscope_current('title'); return $v !== '' ? $v : $t; }, 99);
add_filter('wpseo_metadesc', function ($t) { $v = rankscope_current('description'); return $v !== '' ? $v : $t; }, 99);
add_filter('wpseo_opengraph_desc', function ($t) { $v = rankscope_current('description'); return $v !== '' ? $v : $t; }, 99);
add_filter('rank_math/frontend/title', function ($t) { $v = rankscope_current('title'); return $v !== '' ? $v : $t; }, 99);
add_filter('rank_math/frontend/description', function ($t) { $v = rankscope_current('description'); return $v !== '' ? $v : $t; }, 99);
add_filter('seopress_titles_title', function ($t) { $v = rankscope_current('title'); return $v !== '' ? $v : $t; }, 99);
add_filter('seopress_titles_desc', function ($t) { $v = rankscope_current('description'); return $v !== '' ? $v : $t; }, 99);
add_filter('aioseo_title', function ($t) { $v = rankscope_current('title'); return $v !== '' ? $v : $t; }, 99);
add_filter('aioseo_description', function ($t) { $v = rankscope_current('description'); return $v !== '' ? $v : $t; }, 99);

add_action('wp_head', function () {
	$d = rankscope_current('description');
	if ($d !== '' && rankscope_seo_plugin() === '') echo '<meta name="description" content="' . esc_attr($d) . "\" />\n";
	$s = rankscope_current('schema');
	if ($s !== '') {
		$s = trim(preg_replace('#</?script[^>]*>#i', '', $s));
		if (json_decode($s) !== null) echo '<script type="application/ld+json">' . wp_json_encode(json_decode($s)) . "</script>\n";
	}
}, 2);

/* IndexNow key file: https://yoursite.com/{key}.txt */
add_action('init', function () {
	$k = rankscope_indexnow_key();
	$path = trim(parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH), '/');
	if ($path === $k . '.txt') { header('Content-Type: text/plain'); echo $k; exit; }
	$llms = get_option('rankscope_llms', '');
	if ($path === 'llms.txt' && $llms !== '') { header('Content-Type: text/plain; charset=utf-8'); echo $llms; exit; }
});
