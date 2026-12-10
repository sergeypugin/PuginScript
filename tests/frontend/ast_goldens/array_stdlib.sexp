(program
  (def copy_int_array
    (param int[] source)
    (param int[] destination)
    (returns bool)
    (block
      (if (!= (call len (identifier destination)) (call len (identifier source)))
        (block
          (return false)))
      (var_decl int i 0)
      (while (< (identifier i) (call len (identifier source)))
        (block
          (assign (lv destination (identifier i)) = (index (identifier source) (identifier i)))
          (assign (lv i) += 1)))
      (return true)))
  (def copy_bool_array
    (param bool[] source)
    (param bool[] destination)
    (returns bool)
    (block
      (if (!= (call len (identifier destination)) (call len (identifier source)))
        (block
          (return false)))
      (var_decl int i 0)
      (while (< (identifier i) (call len (identifier source)))
        (block
          (assign (lv destination (identifier i)) = (index (identifier source) (identifier i)))
          (assign (lv i) += 1)))
      (return true)))
  (def clone_int_array
    (param int[] source)
    (returns int[])
    (block
      (var_decl int[] copy (new int (call len (identifier source))))
      (expr (call copy_int_array (identifier source) (identifier copy)))
      (return (identifier copy))))
  (def clone_bool_array
    (param bool[] source)
    (returns bool[])
    (block
      (var_decl bool[] copy (new bool (call len (identifier source))))
      (expr (call copy_bool_array (identifier source) (identifier copy)))
      (return (identifier copy))))
  (def print_int_array
    (param int[] source)
    (block
      (expr (call print "["))
      (var_decl int i 0)
      (while (< (identifier i) (call len (identifier source)))
        (block
          (if (> (identifier i) 0)
            (block
              (expr (call print ", "))))
          (expr (call print (index (identifier source) (identifier i))))
          (assign (lv i) += 1)))
      (expr (call print "]"))))
  (def println_int_array
    (param int[] source)
    (block
      (expr (call print_int_array (identifier source)))
      (expr (call print_char (char 10)))))
  (def print_bool_array
    (param bool[] source)
    (block
      (expr (call print "["))
      (var_decl int i 0)
      (while (< (identifier i) (call len (identifier source)))
        (block
          (if (> (identifier i) 0)
            (block
              (expr (call print ", "))))
          (expr (call print (index (identifier source) (identifier i))))
          (assign (lv i) += 1)))
      (expr (call print "]"))))
  (def println_bool_array
    (param bool[] source)
    (block
      (expr (call print_bool_array (identifier source)))
      (expr (call print_char (char 10)))))
  (def print_str_array
    (param str[] source)
    (block
      (expr (call print "["))
      (var_decl int i 0)
      (while (< (identifier i) (call len (identifier source)))
        (block
          (if (> (identifier i) 0)
            (block
              (expr (call print ", "))))
          (expr (call print (index (identifier source) (identifier i))))
          (assign (lv i) += 1)))
      (expr (call print "]"))))
  (def println_str_array
    (param str[] source)
    (block
      (expr (call print_str_array (identifier source)))
      (expr (call print_char (char 10)))))
  (var_decl int[] original (array 1 2 3))
  (var_decl int[] alias (identifier original))
  (var_decl int[] independent (new int (call len (identifier original))))
  (expr (call println (call copy_int_array (identifier original) (identifier independent))))
  (var_decl int[] cloned (call clone_int_array (identifier original)))
  (assign (lv alias 0) = 9)
  (expr (call println_int_array (identifier original)))
  (expr (call println_int_array (identifier independent)))
  (expr (call println_int_array (identifier cloned)))
  (var_decl bool[] flags (array true false))
  (var_decl bool[] flags_copy (new bool (call len (identifier flags))))
  (expr (call println (call copy_bool_array (identifier flags) (identifier flags_copy))))
  (var_decl bool[] flags_clone (call clone_bool_array (identifier flags)))
  (assign (lv flags 0) = false)
  (expr (call println_bool_array (identifier flags)))
  (expr (call println_bool_array (identifier flags_copy)))
  (expr (call println_bool_array (identifier flags_clone)))
  (var_decl str[] words (array "alpha" "beta"))
  (expr (call println_str_array (identifier words))))
