/* Russian messages for the Select2 widgets used by Django. */
(function ($) {
  'use strict';
  if (!$ || !$.fn.select2 || !$.fn.select2.amd) return;

  function counted(n, one, few, many) {
    var last = n % 10, tail = n % 100;
    if (last === 1 && tail !== 11) return n + ' ' + one;
    if (last >= 2 && last <= 4 && (tail < 12 || tail > 14)) return n + ' ' + few;
    return n + ' ' + many;
  }

  $.fn.select2.amd.define('select2/i18n/ru', [], function () {
    return {
      errorLoading: function () { return 'Не удалось загрузить результаты.'; },
      inputTooLong: function (args) {
        return 'Удалите ' + counted(args.input.length - args.maximum, 'символ', 'символа', 'символов') + '.';
      },
      inputTooShort: function (args) {
        return 'Введите ещё ' + counted(args.minimum - args.input.length, 'символ', 'символа', 'символов') + '.';
      },
      loadingMore: function () { return 'Загружаем ещё…'; },
      maximumSelected: function (args) {
        return 'Можно выбрать не более ' + args.maximum + (args.maximum % 10 === 1 && args.maximum % 100 !== 11 ? ' варианта.' : ' вариантов.');
      },
      noResults: function () { return 'Ничего не найдено.'; },
      searching: function () { return 'Ищем…'; },
      removeAllItems: function () { return 'Очистить выбор'; },
      removeItem: function () { return 'Убрать'; },
      search: function () { return 'Поиск'; }
    };
  });
})(window.jQuery);
