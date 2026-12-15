/*
 * Tag autocomplete with an "existing vs new" status badge (shared by the
 * single-recipe editor and the bulk import review page). ES5 only.
 *
 * tags: list of [name, count] pairs, most popular first (Jinja: known_tags).
 * options.showCounts: render the usage count inside each suggestion (default false).
 * options.labels: [existingText, newText] shown in the badge (default ['✓', '+']).
 * The input may carry data-default, used when the field is blanked out.
 */
function setupTagAutocomplete(input, list, badge, tags, options) {
    if (!input || !list || !badge) return;
    options = options || {};
    var showCounts = !!options.showCounts;
    var labels = options.labels || ['✓', '+'];
    var names = tags.map(function (item) { return item[0].toLowerCase(); });

    function currentFilter() {
        var parts = input.value.split(',');
        return parts[parts.length - 1].trim();
    }

    function updateBadge(value) {
        var checkVal = value;
        if (checkVal.trim() === '') checkVal = input.getAttribute('data-default');
        if (!checkVal || !checkVal.trim()) { badge.classList.add('is-hidden'); return; }

        var terms = checkVal.split(',').map(function (t) { return t.trim().toLowerCase(); }).filter(function (t) { return t; });
        if (terms.length === 0) { badge.classList.add('is-hidden'); return; }

        var exists = terms.every(function (term) { return names.indexOf(term) !== -1; });
        badge.classList.remove('is-hidden');
        badge.className = 'status-badge ' + (exists ? 'status-match' : 'status-new');
        badge.innerText = exists ? labels[0] : labels[1];
    }

    function renderList(filterText) {
        var matches;
        if (!filterText) {
            matches = tags.slice(0, 50); // Default to top 50 popular tags
        } else {
            var term = filterText.toLowerCase();
            matches = tags.filter(function (item) { return item[0].toLowerCase().indexOf(term) > -1; });
        }

        list.innerHTML = '';
        matches.forEach(function (item) {
            var name = item[0];
            var li = document.createElement('li');
            li.className = 'suggestion-item';
            if (showCounts) {
                li.innerHTML = '<span>' + name + '</span><span class="suggestion-count">' + item[1] + '</span>';
                if (filterText && name.toLowerCase() === filterText.toLowerCase()) {
                    li.style.fontWeight = 'bold';
                    li.style.color = '#fff';
                }
            } else {
                li.innerText = name;
            }

            li.addEventListener('mousedown', function (e) { e.preventDefault(); });
            li.addEventListener('click', function () {
                var terms = input.value.split(',');
                terms.pop();
                terms.push(name);
                input.value = terms.join(', ') + ', ';
                list.classList.remove('visible');
                updateBadge(input.value);
                input.focus();
            });
            list.appendChild(li);
        });

        if (matches.length > 0) {
            list.classList.add('visible');
        } else {
            list.classList.remove('visible');
        }
    }

    input.addEventListener('input', function () {
        updateBadge(this.value);
        renderList(currentFilter());
    });

    input.addEventListener('focus', function () {
        renderList(currentFilter());
    });

    input.addEventListener('blur', function () {
        if (this.value.trim() === '') {
            var def = this.getAttribute('data-default');
            if (def) { this.value = def; updateBadge(def); }
        }
        // Delay hiding the list so clicks register
        setTimeout(function () { list.classList.remove('visible'); }, 200);
    });

    updateBadge(input.value);
}