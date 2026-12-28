String.prototype.capitalize = function()
{
    return this.charAt(0).toUpperCase() + this.slice(1);
}

// Add case-insensitive "icontains" jquery selector
jQuery.expr.pseudos.icontains = jQuery.expr.createPseudo(function (text)
{
    return function (elem)
	{
        return jQuery(elem).text().toUpperCase().indexOf(text.toUpperCase()) >= 0;
    };
});

// This function allows making regular interval calls to a function only when the tab/window is visible.
// It also gets called when the tab/window becomes visible (changing tabs, minimizing the window, etc.)
// This function is safe in the sense that it can be called multiple times with the same function.
// It will clear any previously set events and replace them with the new ones.
let function_handlers = {};
function set_interval_when_visible(doc, function_to_repeat, time)
{
	const function_name = function_to_repeat.name;
	if (!function_name)
	{
		console.error("You can only call 'set_interval_when_visible' with a named function");
	}
	let call_function_when_visible = function ()
    {
		if (!doc.hidden) function_to_repeat();
	}
	if (function_handlers[function_name])
	{
		// Clear the previous event and interval handler
		doc.removeEventListener("visibilitychange", function_handlers[function_name][0]);
		clearInterval(function_handlers[function_name][1]);
	}
	if (time)
	{
		doc.addEventListener("visibilitychange", call_function_when_visible);
		let intervalHandle = setInterval(call_function_when_visible, time);
		if (function_name)
		{
			// Save new event and handler
			function_handlers[function_name] = [call_function_when_visible, intervalHandle];
		}
	}
}

// This function allows any page to switch between content tabs in
// the Bootstrap framework. It is generally called upon loading the page.
function switch_tab(element)
{
	element.preventDefault();
	$(this).tab('show');
}

function set_item_link_callback(callback)
{
	$("a[data-item-type='tool'], a[data-item-type='area'], a[data-item-type='personal-schedule']").each(function()
	{
		$(this).on("click", {"callback": callback}, callback);
	});
}

function set_item_checkbox_callback(callback)
{
	$("input[type='checkbox'][data-item-type='tool'], input[type='checkbox'][data-item-type='area'], input[type='checkbox'][data-item-type='personal-schedule']").each(function()
	{
		$(this).on("click", {"callback": callback}, callback);
	});
}

// This function allows categories in the tool tree sidebar to be expanded and collapsed.
// It must be called upon loading any page that uses the tool tree.
function enable_item_tree_toggling()
{
	$('label.tree-toggler').on('click', toggle_branch);
}

// This function toggles a tool category branch for the sidebar in the calendar and tool control pages.
function toggle_branch()
{
	$(this).parent().children('ul.tree').toggle(300, save_sidebar_state);
}

function on_item_search_selection(jquery_event, search_selection, dataset_name)
{
	$('#item_search').typeahead('val', '');
	expand_to_item(search_selection.id, search_selection.type);
}

// This function toggles all parent categories of a tool/area and selects the tool.
function expand_to_item(id, type)
{
	let item = $("#"+type+"-"+id);
	set_selected_item(item, true);
	item.trigger('click').parents('ul.tree').show();
}

function toggle_categories()
{
	let sidebar_expanded = $("#sidebar").attr("aria-expanded") || "false";
	sidebar_expanded === "true" ? collapse_all_categories(): expand_all_categories();
}

// This function expands all tool category branches for the sidebar in the calendar and tool control pages.
function expand_all_categories()
{
	$(".item_tree ul.tree.area-list").show();
	$(".item_tree ul.tree.tool-list").show();
	$("#search").trigger('focus');
	$("#sidebar").attr("aria-expanded", true);
	$("#expand_collapse_icon").removeClass("glyphicon-resize-full").removeClass("glyphicon-resize-small").addClass("glyphicon-resize-small");
	save_sidebar_state();
}

// This function collapses all tool category branches for the sidebar in the calendar and tool control pages.
function collapse_all_categories()
{
	$(".item_tree ul.tree.tool-list").hide();
	$(".item_tree ul.tree.area-list").hide();
	$("#search").trigger('focus');
	$("#sidebar").attr("aria-expanded", false);
	$("#expand_collapse_icon").removeClass("glyphicon-resize-full").removeClass("glyphicon-resize-small").addClass("glyphicon-resize-full");
	save_sidebar_state();
}

function toggle_my_tools(tools)
{
	// Toggle local storage data value
	if (localStorage.getItem("showMyTools") === "true")
	{
		localStorage.setItem("showMyTools", "false");
	}
	else
	{  // Item showMyTools is 'false' or not set.
		localStorage.setItem("showMyTools", "true");
	}

	set_my_tools_button_status(localStorage.getItem("showMyTools") === "true");

	update_tool_list_display("toggle", tools);
	if (localStorage.getItem("showMyTools") === "true")
	{
		hide_empty_tool_categories();
	}
	else
	{
		show_all_tool_categories();
	}
}

function update_tool_list_display(item_function, my_tool_list)
{
	// Go through the list of tools in the sidebar and toggle the ones that are in the list
	$("a[data-item-type='tool']").each((index, item) =>
	{
		let $item = $(item);
		if (!my_tool_list.includes($item.attr("data-item-id")))
		{
			$item.closest("li")[item_function]();
		}
	})
}

function hide_empty_tool_categories()
{
	$("li.tool-category").each((catIdx, category) =>
	{
		let categoryHasItem = false;
		$(category).find("li>a").each((toolIdx, tool) =>
		{
			let toolStyle = $(tool).parent("li").attr("style");

			if (toolStyle === undefined || toolStyle !== "display: none;")
			{
				categoryHasItem = true;
				return;
			}
		});

		if (!categoryHasItem)
		{
			$(category).hide();
		}
	})
}

function show_all_tool_categories()
{
	$("li.tool-category").each((catIdx, category) =>
	{
		$(category).show();
	});
	apply_tool_category_filter();
}

// Build a Select2 multi-select of top-level tool categories from the item tree
// and wire it to filter visible categories. The selection (a list of category
// names) persists in localStorage so it survives reloads and navigation between
// the calendar and tool control pages.
function setup_tool_category_filter()
{
	let tool_tree_jq = $("#tool_tree");
	if (tool_tree_jq.length === 0) return;

	let categories = [];
	let seen = {};
	tool_tree_jq.children("li.tool-category").each(function ()
	{
		let name = $(this).children("label").find("div").first().text().trim();
		if (name && !seen[name])
		{
			seen[name] = true;
			categories.push(name);
		}
	});
	if (categories.length === 0) return;

	let escape_html = function (str) { return $("<div>").text(str).html(); };
	let options = "";
	categories.forEach(function (cat)
	{
		let escaped = escape_html(cat);
		options += '<option value="' + escaped + '">' + escaped + '</option>';
	});

	let select_html =
		'<div style="margin-top: 10px;">' +
		'<select id="tool_category_filter" class="form-control sidebar-item" multiple aria-label="Filter tools by category">' +
		options +
		'</select>' +
		'<div style="margin-top: 10px;">';
	tool_tree_jq.before(select_html);
	let select_jq = $("#tool_category_filter");

	// Drop any saved categories that no longer exist.
	let saved = parse_tool_category_filter().filter(function (cat) { return categories.indexOf(cat) !== -1; });
	save_tool_category_filter(saved);
	select_jq.val(saved);

	if (typeof $.fn.select2 !== "undefined")
	{
		select_jq.select2(
		{
			placeholder: " Filter categories",
			allowClear: true,
			width: "100%",
			closeOnSelect: true
		});
	}

	select_jq.on("change", function ()
	{
		let selected = $(this).val() || [];
		save_tool_category_filter(selected);
		apply_tool_category_filter();
	});

	apply_tool_category_filter();
}

function parse_tool_category_filter()
{
	let stored = localStorage.getItem("toolCategoryFilter");
	if (!stored) return [];
	let parsed = JSON.parse(stored);
	return Array.isArray(parsed) ? parsed : [];
}

function save_tool_category_filter(selected)
{
	localStorage.setItem("toolCategoryFilter", JSON.stringify(selected));
}

function apply_tool_category_filter()
{
	let selected = parse_tool_category_filter();
	$("#tool_tree").children("li.tool-category").each(function ()
	{
		let name = $(this).children("label").find("div").first().text().trim();
		if (selected.length === 0 || selected.indexOf(name) !== -1)
		{
			$(this).show();
		}
		else
		{
			$(this).hide();
		}
	});
	// Maintain the "my tools" filter on top of the category filter.
	if (localStorage.getItem("showMyTools") === "true")
	{
		hide_empty_tool_categories();
	}
}

function set_my_tools_button_status(btn_active)
{
	if (btn_active)
	{
		$("#my_tools_btn").addClass("active");
	}
	else
	{
		$("#my_tools_btn").removeClass("active");
	}
}

function toggle_item_categories(item_type)
{
	let one_visible = $(".item_tree ul.tree." + item_type + "-list li:visible").length > 0;
	if (one_visible)
	{
		$(".item_tree ul.tree." + item_type + "-list").hide();
	}
	else
	{
		$(".item_tree ul.tree." + item_type + "-list").show();
	}
	$("#search").trigger('focus');
	save_sidebar_state();
}

function get_checked_items()
{
	const items = [];
	$('.item-checkbox:checkbox:checked').each(function()
	{
		items.push({
			id: $(this).data('item-id'),
			type: $(this).data('item-type'),
		});
	});
	return items;
}

function set_checked_item_by_id(item_id, item_type)
{
	let item = $("#checkbox-" + item_type + "-" + item_id);
	if(item.length === 1)
	{
		item.prop('checked', true)
	}
}

function clear_checked_items()
{
	$('.item-checkbox:checkbox').removeAttr('checked');
}

function get_selected_item()
{
	let selected_item = $(".selected");
	// Exactly one thing should be selected at a time, otherwise there's an error.
	if (!(selected_item && selected_item.length === 1))
	{
	return undefined;
	}
	let jq_selected_item = $(selected_item[0]);
	// Check if the selected item is a special link and return its item-id. Otherwise, get all the info.
    if(jq_selected_item.closest("ul#extra-links").length > 0)
    {
        return jq_selected_item.data("item-id");
    }

	return JSON.stringify({'id': jq_selected_item.data('item-id'), 'type': jq_selected_item.data('item-type'), 'element_name': jq_selected_item.data('item-name')});
}

// This function visually highlights a clicked link with a gray background.
function set_selected_item(element, save_state)
{
	save_state = save_state || false;
	$("#sidebar a").removeClass('selected');
	$(element).addClass('selected');
	if (save_state)
	{
		save_sidebar_state();
	}
	const element_is_tool = $(element).data('item-type') === 'tool';
	const tool_info_url = localStorage.getItem("calendarToolInfoUrl");
	if (element_is_tool && tool_info_url)
	{
		$("#calendar-selected-element").load(tool_info_url.replace('999', $(element).data('item-id')));
	}
	else
	{
		// for everything that is not a tool
		const element_name = $(element).data("item-name") || $(element).text();
		const element_name_div = '<div class="label label-primary" id="calendar-selected-element-name">{{ element }}</div>';
		$("#calendar-selected-element").html(element_name_div.replace('{{ element }}', element_name));
	}
}

function set_selected_item_by_id(item_id, item_type)
{
	let item = $("#" + item_type + "-" + item_id);
	if(item.length === 1)
	{
		set_selected_item(item);
	}
}

function set_selected_item_by_class(item_class)
{
	let item = $("."+item_class);
	if(item.length === 1)
	{
		set_selected_item(item);
	}
}

function is_selected_item_a_link(item)
{
    try
    {
        JSON.parse(item);
        return false;
    }
    catch (err)
    {
        return true;
    }
}

function save_sidebar_state()
{
	let showMyTools = localStorage.getItem("showMyTools");
	let calendarToolInfoUrl = localStorage.getItem("calendarToolInfoUrl");
	let toolCategoryFilter = localStorage.getItem("toolCategoryFilter");

	localStorage.clear();
	localStorage["sidebarExpanded"] = $("#sidebar").attr("aria-expanded") || "false";
	let categories = $(".item_tree ul.tree");
	for(let c = 0; c < categories.length; c++)
	{
		let category = categories[c].getAttribute('data-category');
		localStorage[category] = $(categories[c]).is(':visible');
	}
	let selected_item = get_selected_item();
	if (selected_item)
	{
		localStorage['Selected item ID'] = selected_item;
	}

	let checked_items = get_checked_items();
	if(checked_items && checked_items.length > 0)
    {
		localStorage['Checked Items'] = JSON.stringify(checked_items);
	}

	if(showMyTools !== null)
    {
		localStorage.setItem("showMyTools", showMyTools);
	}
	if (calendarToolInfoUrl !== null)
	{
		localStorage.setItem("calendarToolInfoUrl", calendarToolInfoUrl);
	}
	if (toolCategoryFilter !== null)
	{
		localStorage.setItem("toolCategoryFilter", toolCategoryFilter);
	}
}

function load_sidebar_state()
{
	let sidebar_expanded = localStorage.getItem("sidebarExpanded");
	if (sidebar_expanded === "true")
	{
		$("#expand_collapse_icon").addClass("glyphicon-resize-small");
	}
	else
	{
		$("#expand_collapse_icon").addClass("glyphicon-resize-full");
	}
	$("#sidebar").attr("aria-expanded", sidebar_expanded);
	let categories = $(".item_tree ul.tree");
	for(let c = 0; c < categories.length; c++)
	{
		let category = categories[c];
		let name = category.getAttribute('data-category');
		let state = localStorage[name];
		if(state === "true")
		{
			$(category).show();
		}
		else
		{
			$(category).hide();
		}
	}
	let selected = localStorage['Selected item ID'];
	if (is_selected_item_a_link(selected))
	{
		set_selected_item_by_class(selected);
	}
    else if (selected)
	{
		let selected_item = JSON.parse(selected);
		set_selected_item_by_id(selected_item.id, selected_item.type);
	}

	let checked_items = localStorage['Checked Items'];
	if(checked_items)
    {
		JSON.parse(checked_items).forEach(function (item)
        {
			set_checked_item_by_id(item.id, item.type);
		});
	}
}

function load_my_tools(tools)
{
	// Set available tool button status
	let myToolButtonState = localStorage.getItem("showMyTools") === "true";
	set_my_tools_button_status(myToolButtonState);

	// Display the list of tools according to the 'myToolButtonState' value
	update_tool_list_display(myToolButtonState?"hide":"show", tools);
	if (myToolButtonState)
	{
		hide_empty_tool_categories();
	}
	else
	{
		show_all_tool_categories();
	}
}


// Use this function to display a Bootstrap modal when an AJAX call is successful and contains content to render.
// Use this function with ajax_get(), ajax_post() or other similar functions.
function ajax_success_callback(response, status, xml_http_request)
{
	if (typeof hide_spinner === "function")
	{
		hide_spinner();
	}

	if(response)
	{
		$("#dialog .modal-content").html(response);
		$("#dialog").modal('show');
	}
}

// This function returns a callback. Upon AJAX message failure, the
// callback displays the error message in a Bootstrap modal dialog.
// Use this function with ajax_get(), ajax_post() or other similar functions.
function ajax_failure_callback(title, preface)
{
	preface = preface || "";
	function callback(xml_http_request, status, exception)
	{
		if (typeof hide_spinner === "function")
		{
			hide_spinner();
		}

		let dialog_contents =
			"<div class='modal-header'>" +
			"<button type='button' class='close' data-dismiss='modal' aria-label='Modal close button'>&times;</button>" +
			"<h4 id='modal-description-label' class='modal-title'>" + title + "</h4>" +
			"</div>" +
			"<div class='modal-body'>" +
			[preface, xml_http_request.responseText].join(" ") +
			"</div>";
		$("#dialog .modal-content").html(dialog_contents);
		$("#dialog").modal('show');
	}

	return callback;
}

function ajax_complete_callback(title, preface)
{
	preface = preface || "";
	function callback(response, status, xml_header_request)
	{
		if (typeof hide_spinner === "function")
		{
			hide_spinner();
		}

		if (status !== "error")
		{
			return;
		}
		let dialog_contents =
			"<div class='modal-header'>" +
			"<button type='button' class='close' data-dismiss='modal' aria-label='Modal close button'>&times;</button>" +
			"<h4 id='modal-description-label' class='modal-title'>" + title + "</h4>" +
			"</div>" +
			"<div class='modal-body'>" +
			[preface, xml_header_request.responseText].join(" ") +
			"</div>";
		$("#dialog .modal-content").html(dialog_contents);
		$("#dialog").modal('show');
	}

	return callback;
}

// Take all the elements in a form and put them in a JavaScript object.
// NOTE: This will not work when multiple values are submitted for the same input (checkboxes, hidden inputs)
// Only the last input name/value will be submitted
function serialize(form_selector, ajax_message)
{
	if (ajax_message === undefined)
	{
		ajax_message = {};
	}
	let form_values = $(form_selector).serializeArray();
	for(let c = 0; c < form_values.length; c++)
		ajax_message[form_values[c].name] = form_values[c].value;
	return ajax_message;
}


/**
 * Merges two query strings into one, optionally overriding existing parameters.
 */
function merge_query_strings(query_string, new_query_string, override_existing_parameters)
{
	override_existing_parameters = override_existing_parameters || false;
    query_string = query_string.startsWith('?') ? query_string.substring(1) : query_string;

	let original_params = new URLSearchParams(query_string);
	let new_params = new URLSearchParams(new_query_string);

	let result_params = new URLSearchParams();
	// If overriding, only add the parameters from the original params who are not present in the new params
	original_params.forEach((value, key) =>
	{
		if (!override_existing_parameters || !new_params.has(key))
		{
			result_params.append(key, value);
		}
	});
	// Now add all the ones from new params
	new_params.forEach((value, key) => {result_params.append(key, value)});
	return result_params.toString();
}

function ajax_get(url, contents, success_callback, failure_callback, always_callback, traditional_serialization)
{
	ajax_message(url, "GET", contents, success_callback, failure_callback, always_callback, traditional_serialization)
}

function ajax_post(url, contents, success_callback, failure_callback, always_callback, traditional_serialization)
{
	if(contents === undefined)
	{
		contents = {};
	}
	if (contents.constructor === Object)
    {
        contents = $.param(contents)
    }
	//noinspection JSUnresolvedFunction
	contents += "&csrfmiddlewaretoken=" + csrf_token();
	ajax_message(url, "POST", contents, success_callback, failure_callback, always_callback, traditional_serialization)
}

function ajax_message(url, type, contents, success_callback, failure_callback, always_callback, traditional_serialization)
{
	let options =
	{
		"data": contents,
		"type": type,
		"traditional": traditional_serialization === true
	};
	let message = jQuery.ajax(url, options);
	if(success_callback !== undefined)
	{
		message.done(success_callback);
	}
	if(failure_callback !== undefined)
	{
		message.fail(failure_callback);
	}
	if(always_callback !== undefined)
	{
		message.always(always_callback);
	}
}

//noinspection JSUnusedGlobalSymbols
function on_change_configuration(url, configuration_id, slot, choice)
{
	let reconfiguration_properties =
	{
		"configuration_id": configuration_id,
		"slot": slot,
		"choice": choice
	};
	let failure_dialog = ajax_failure_callback("Configuration change failed", "There was a problem while changing this tool's configuration.");
	ajax_post(url, reconfiguration_properties, undefined, failure_dialog);
}

function autofocus(selector)
{
	$("#dialog").one('shown.bs.modal', function()
	{
		$(selector).trigger('focus');
	});
}

function toggle_details(element, open, closed)
{
    const closed_chevron = closed || "down";
    const open_chevron = open || "right";
    $(element).children('.chevron').toggleClass('glyphicon-chevron-' + open_chevron + ' glyphicon-chevron-' + closed_chevron, 200);
    return false;
}

function add_to_list(list_selector, on_click, id, text, removal_title, input_name, readonly)
{
	if (readonly === undefined)
	{
		readonly = false;
	}
	let div_id = input_name + "_" + id;
	let div_id_selector = "[id='" + div_id + "']"; // safer than using '#' + div_id
	let addition = '<div id="' + div_id + '">';
	if (!readonly)
	{
		// use parsehtml to make sure there are no HTML tags in the title
		addition += '<a href="javascript:' + on_click + '(\'' + id + '\')" class="grey hover-black" title="' + $($.parseHTML(removal_title)).text() + '">' +
		'<span class="glyphicon glyphicon-remove-circle"></span>' +
		'</a> ';
	}
	addition += text +
	'<input type="hidden" name="' + input_name + '" value="' + id + '"><br>' +
	'</div>';
	const non_empty_inputs = $(list_selector).find('input').filter(function()
	{
    	return $(this).val().trim() !== '';
	});
	if(non_empty_inputs.length === 0) // If the list is empty, then replace the empty message with the list item.
	{
		$(list_selector).html(addition);
	}
	else if($(div_id_selector).length === 0) // Only add the element if it's not already in the list.
	{
		$(list_selector).append(addition);
	}
}

function remove_from_list(list_selector, div_id_selector, emptyMessage)
{
	$(list_selector + " > " + div_id_selector).remove();
	if($(list_selector).find('input').length === 0) // If the list is empty, then replace it with the empty message.
	{
		$(list_selector).html(emptyMessage);
	}
}

// From http://twitter.github.io/typeahead.js/examples/
function matcher(items, search_fields)
{
	return function find_matches(query, callback)
	{
		// An array that will be populated with substring matches
		let matches = [];

		// Regular expression used to determine if a string contains the substring `query`
		let matching_regular_expression = new RegExp(query, 'i');

		// Iterate through the pool of strings and for any string that
		// contains the substring `query`, add it to the `matches` array
		$.each(items, function(item_index, item)
		{
			$.each(search_fields, function(search_field_index, search_term)
			{
				if(search_term in item && matching_regular_expression.test(item[search_term]))
				{
					// The typeahead jQuery plugin expects suggestions to a
					// JavaScript object, refer to typeahead docs for more info
					if (matches.indexOf(item) === -1)
					{
						// Only add if it's not already in the list
						matches.push(item);
					}
				}
			});
		});

		callback(matches);
	};
}

(function($)
{
	// This jquery plugin is an extension of .load() that will work with multipart form-data
	// Example usage:
	// ("#my-div-element").load_multipart("http://example.com/submit", $("#my_form")[0], complete_callback);
	$.fn.load_multipart = function(url, form, callback)
	{
		let self = this;
		let response;
		$.ajax(
		{
			url: url,
			type: "POST",
			data: new FormData(form),
			contentType: false,
			cache: false,
			processData:false,
			success: function(data) { response = arguments; self.html(data); },
			complete: callback && function( jqXHR, status )
			{
				self.each( callback, response || [ jqXHR.responseText, status, jqXHR ] );
			}
		});
		return self;
	}
	// This jQuery plugin integrates Twitter Typeahead directly with default parameters and search function.
	//
	// Example usage:
	// function on_select(jquery_event, search_selection, dataset_name)
	// {
	//     ... called when an item is selected ...
	// }
	// $('#search').autocomplete('fruits', on_select, [{name:'apple', id:1}, {name:'banana', id:2}, {name:'cherry', id:3}]);
	// It can also be used with a URL
	// $('#search').autocomplete('fruits', on_select, 'search_url');
	$.fn.autocomplete = function(dataset_name, on_select, items_or_url, hide_type, show_on_focus)
	{
		hide_type = hide_type || false;
		show_on_focus = show_on_focus || false;
		let search_fields = ['name', 'application_identifier'];
		let dataset =
		{
			name: dataset_name,
			displayKey: 'name',
			templates:
			{
				'suggestion': function(data)
				{
					let result = data['name'];
					if(!hide_type && data['type'])
					{
						result += '<br><span style="font-size:small; font-weight:bold; color:#bbbbbb">' + data['type'].capitalize() + '</span>';
					}
					if(data['application_identifier'])
					{
						result += '<span style="font-size:small; font-weight:bold; color:#bbbbbb" class="pull-right">' + data['application_identifier'] + '</span>';
					}
					return result;
				}
			}
		};
		if (Array.isArray(items_or_url))
		{
			dataset['source'] = matcher(items_or_url, search_fields);
		}
		else
		{
			dataset['async'] = true;
			dataset['source'] = function (query, process)
			{
				return $.ajax(
				{
					url: items_or_url,
					type: 'GET',
					data: {query: query},
					dataType: 'json',
					success: function (json)
					{
						return process(json);
					}
				});
			};
		}
		this.typeahead(
			{
				minLength: show_on_focus ? 0: 1,
				hint: false,
				highlight: false
			},
			dataset
		);
		this.on('typeahead:selected', on_select);
		let el = this;
		if (show_on_focus)
		{
			el.on('typeahead:opened', function()
			{
        		let ev = $.Event("keydown");
    			ev.keyCode = ev.which = 40;
    			el.trigger(ev);

    			return true
			});
		}
		return this;
	};
}(jQuery));

// HTTP error 403 (unauthorized) is returned when the user's session
// has timed out and the web page makes an AJAX request. This 403 response
// is generated by the custom Django middleware called SessionTimeout.
// This function is registered as a global callback for AJAX completions
// in /templates/base.html so that when error 403 is returned, the browser
// is redirected to the logout page, and then further redirected to the login
// page. This design is useful because some of NEMO's pages (such as the
// Calendar, Tool Control, and Status Dashboard) make regular polling AJAX requests.
function navigate_to_login_on_session_expiration(event, xhr, status, error)
{
	if(xhr.status === 403)
	{
		$("#logout-form").submit();
	}
}

// This function, as its name indicates, will submit a form and disable the button
// Use it on an input submit onclick attribute: onclick="submit_and_disable(this)"
// Note: Depending on how validation is handled, this might not work if the form is invalid
// Note: this doesn't trigger "onsubmit" on the form itself.
function submit_and_disable(input_submit)
{
	if (input_submit.form.checkValidity())
	{
		// Add input name and value since js submit skips it
		if (input_submit.name)
		{
			$(input_submit.form).append($('<input>', {
				type: 'hidden',
				name: input_submit.name,
				value: input_submit.value
			}));
		}
		$(input_submit.form).submit();
		input_submit.disabled = true;
	}
}

function auto_size_textarea(textarea, rows)
{
	if (textarea)
	{
		textarea.rows = rows || 1;
		const content = textarea.value || '';
		const placeholder = textarea.placeholder || '';

        if (content || placeholder)
        {
            textarea.style.height = '';
            let content_height = textarea.scrollHeight;
            if (!content_height)
            {
                // Create a temporary element to measure the actual size (in case it's hidden or only has placeholder)
                const temp_div = document.createElement('div');
                temp_div.style.visibility = 'hidden';
                temp_div.style.position = 'absolute';
                temp_div.style.whiteSpace = 'pre-wrap';
                temp_div.style.font = window.getComputedStyle(textarea).font; // Match font style and size

                temp_div.textContent = content || placeholder;
                document.body.appendChild(temp_div);
                content_height = temp_div.scrollHeight;
                document.body.removeChild(temp_div);
            }
            textarea.style.height = content_height + (textarea.scrollHeight ? 3: 15) + 'px';
        }
	}
}

function set_start_end_datetime_pickers(start_jq, end_jq, properties, set_end_date)
{
	start_jq.datetimepicker(properties);
	end_jq.datetimepicker(properties);
	let end_date_picker = end_jq.data("DateTimePicker");
	start_jq.on("dp.change", function (e)
		{
			if (set_end_date == null || !set_end_date) end_date_picker.minDate(e.date);
			else end_date_picker.date(e.date);
		}
	);
}

function sort_compare(element)
{
	return element.innerText.toLowerCase().trim();
}

function sort_elements(list_element, selector, sort_function)
{
	let list, i, switching, b, shouldSwitch;
	list = list_element;
	switching = true;
	while (switching)
	{
		switching = false;
		b = $(list).find(selector);
		for (i = 0; i < (b.length - 1); i++)
		{
			shouldSwitch = false;
			let comp_function = sort_function || sort_compare
			if (comp_function(b[i]) > comp_function(b[i + 1]))
			{
				shouldSwitch = true;
				break;
			}
		}
		if (shouldSwitch)
		{
			b[i].parentNode.insertBefore(b[i + 1], b[i]);
			switching = true;
		}
	}
}

function wait_for_element(selector)
{
    return new Promise(resolve =>
	{
        if (document.querySelector(selector))
		{
            return resolve(document.querySelector(selector));
        }

        const observer = new MutationObserver(mutations =>
		{
            if (document.querySelector(selector))
			{
                resolve(document.querySelector(selector));
                observer.disconnect();
            }
        });

        observer.observe(document.body,
		{
			childList: true,
			subtree: true
		});
    });
}

function set_multiple_colors(element, colors)
{
	// Create a vertical gradient with every color given, evenly distributed
	if (Array.isArray(colors))
    {
		if (colors.length === 1)
        {
			element.css({"background-color": colors[0]});
		}
        else
        {
			const interval = 100 / colors.length;
			let percentage = interval;
			let css_background = "linear-gradient(90deg, ";
			colors.forEach(function (color, index)
            {
				css_background += color + " " + percentage + "%";
				if (index !== colors.length - 1)
                {
					css_background += ", ";
				}
				if (index !== 0 && index !== colors.length - 1)
                {
					percentage += interval
					css_background += color + " " + percentage + "%, ";
				}
			});
			css_background += ")";
			element.css({"background-image": css_background});
		}
	}
}

function collapse_navbar(max_width, max_height)
{
	let width = max_width || 768; /* Bootstrap  */
	let height = max_height || 52;
	if (window.matchMedia('(max-width: ' + width + 'px)').matches)
	{
		$("body").removeClass("force-navbar-collapse");
	}
	else if ($("#site-navigation").height() > height)
	{
		$("body").addClass("force-navbar-collapse");
	}
}

function table_search(table_id, always_show_rows)
{
	always_show_rows = always_show_rows || [];
	return function ()
	{
		let rows = $("#"+table_id).find("tr").hide();
		if (this.value.length)
		{
			let data = this.value.split(" ");
			$.each(data, function (i, v)
			{
				$.each(rows, function(i, row)
				{
				   let $row = $(row);
				   if (always_show_rows.includes(i)) {$row.show();return true;}
				   // Only look at tds within the row that don't have "display:none", so we don't only look at visible cells
				   if ($row.find("td").filter(function() { return $(this).css('display') !== 'none'; }).filter(":icontains('" + v + "')").length !== 0)
				   {
					   $row.closest('tbody').show();
					   $row.show();
				   }
				});
			});
		}
		else
		{
			rows.show();
		}
	}
}

/**
 * Creates a URL by replacing placeholder values in a Django URL template
 * @param {string} urlTemplate - Django URL template with placeholders
 * @param {Array} placeholders - Array of placeholder values used in the URL template
 * @param {Array} actualValues - Array of actual values to replace the placeholders
 * @return {string} The URL with placeholders replaced by actual values
 */
function build_django_url(urlTemplate, placeholders, actualValues)
{
    // Validate input
    if (!urlTemplate || !placeholders || !actualValues)
    {
        console.error('Missing required parameters');
        return undefined;
    }

    if (placeholders.length !== actualValues.length)
    {
        console.error('Mismatch between placeholders and actual values count');
        return undefined;
    }

    // Make each array strings, just to be safe
    placeholders = placeholders.map(String);
    actualValues = actualValues.map(String);

    // Split URL into segments
    const segments = urlTemplate.split('/');

    // Create a map of segment indices to their placeholder values
    const placeholderIndices = {};

    // Find all placeholders in the URL segments
    placeholders.forEach(placeholder =>
    {
        const placeholderStr = String(placeholder);
        const index = segments.indexOf(placeholderStr);
        if (index !== -1)
        {
            placeholderIndices[index] = placeholderStr;
        }
    });

    // Replace placeholders with actual values
    Object.entries(placeholderIndices).forEach(([index, placeholder], i) =>
    {
        // Find which placeholder this is in the original array
        const placeholderIndex = placeholders.indexOf(placeholder);
        // Use the corresponding actual value
        if (placeholderIndex !== -1)
        {
            segments[index] = actualValues[placeholderIndex];
        }
    });

    // Rejoin URL segments
    return segments.join('/');
}

// pickadate/pickatime use the browser's clock for "today"/"now" (highlight, "Today" button, etc.).
// This makes them use the facility's time instead, given as wall-clock milliseconds (see the wall_clock_ms template filter).
function set_pickers_now(wall_clock_ms, ...pickers)
{
	let now = new Date(wall_clock_ms);
	pickers.forEach(function(picker)
	{
		let is_time_picker = 'interval' in picker.component.item;
		let value = is_time_picker ? [now.getUTCHours(), now.getUTCMinutes()] : [now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate()];
		picker.set('highlight', value, {muted: true});
		picker.component.item.now = picker.get('highlight');
		picker.render();
	});
}

// Returns the wall-clock milliseconds (same as the wall_clock_ms template filter) for a pickadate date item and minutes in the day
function picker_wall_clock_ms(date_item, minutes)
{
	return Date.UTC(date_item.year, date_item.month, date_item.date, 0, minutes);
}
